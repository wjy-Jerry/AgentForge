"""Bounded source retrieval with lexical ranking and static Python import expansion."""

from __future__ import annotations

import ast
import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from harness.context import source_files

MAX_SOURCE_BYTES = 8_000_000
_DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_STOP_WORDS = frozenset("a an are can code component does for from how in is of on or that the to what where which who with".split())


def _words(text: str) -> set[str]:
    split = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    return set(re.findall(r"[^\W_]{2,}", split.casefold())) - _STOP_WORDS


def _python_tree(path: str, text: str):
    if not path.endswith(".py"):
        return None
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return None


def _definitions(body, prefix=""):
    for node in body:
        if isinstance(node, _DEFINITIONS):
            symbol = prefix + node.name
            start = min([node.lineno, *(decorator.lineno for decorator in node.decorator_list)])
            yield symbol, start, node.end_lineno
            yield from _definitions(node.body, symbol + ".")


def _module(path: str, source_roots: tuple[str, ...] = ()) -> str:
    pure = PurePosixPath(path)
    parts = pure.parts[:-1] if pure.name == "__init__.py" else pure.with_suffix("").parts
    if parts and parts[0] in source_roots:
        parts = parts[1:]
    return ".".join(parts)


def _dependencies(path: str, tree, modules: dict[str, str], source_roots=()) -> dict[str, dict[str, str]]:
    module = _module(path, source_roots)
    package = module if path.endswith("/__init__.py") else module.rpartition(".")[0]
    dependencies: dict[str, dict[str, str]] = {}

    def add(module_name, local_name, remote_symbol):
        target = modules.get(module_name)
        if target and target != path:
            dependencies.setdefault(target, {})[local_name] = remote_symbol

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                add(alias.name, alias.asname or alias.name.split(".")[0], "")
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = package.split(".") if package else []
                if len(parts) < node.level:
                    continue
                base = ".".join([*parts[:len(parts) - node.level + 1], *([base] if base else [])])
            for item in node.names:
                if item.name == "*":
                    continue
                module_name = f"{base}.{item.name}" if base else item.name
                local_name = item.asname or item.name
                if module_name in modules:
                    add(module_name, local_name, "")
                elif base:
                    add(base, local_name, item.name)
    return dependencies


@dataclass(frozen=True)
class Chunk:
    path: str
    start: int
    end: int
    symbol: str
    text: str
    digest: str
    title: set[str]
    words: set[str]

    def evidence(self, provenance, relation, via=None):
        row = dict(path=self.path, start=self.start, end=self.end, lines=f"{self.start}-{self.end}",
                   symbol=self.symbol, text=self.text, digest=self.digest, relation=relation, **provenance)
        if via:
            row["via"] = via
        return row


class StructuralIndex:
    def __init__(self, files, *, source: str, commit_sha: str | None = None, source_roots: tuple[str, ...] = ()):
        self.provenance = {"source": source}
        self.chunks: list[Chunk] = []
        trees = {}
        index_digest = hashlib.sha256()
        total_bytes = 0
        self.truncated = False
        for path, raw in files:
            total_bytes += len(raw)
            if total_bytes > MAX_SOURCE_BYTES:
                self.truncated = True
                break
            digest = hashlib.sha256(raw).hexdigest()
            index_digest.update(path.encode("utf-8") + b"\0" + digest.encode("ascii"))
            text = raw.decode("utf-8", errors="replace")
            lines = text.splitlines()
            tree = _python_tree(path, text)
            if tree:
                trees[path] = tree
            definitions = list(_definitions(tree.body)) if tree else []
            groups = {
                (start, min(start + 23, len(lines)), "") for start in range(1, len(lines) + 1, 24)
            }
            groups.update((start, min(end, start + 35), symbol) for symbol, start, end in definitions)
            for start, end, symbol in sorted(groups):
                excerpt = "\n".join(line[:500] for line in lines[start - 1:end])[:3200]
                self.chunks.append(Chunk(path, start, end, symbol, excerpt, digest,
                                         _words(path + " " + symbol), _words(excerpt)))
        modules = {_module(path): path for path in trees}
        for path in trees:
            module = _module(path, source_roots)
            if module:
                modules.setdefault(module, path)
        self.dependencies = {path: _dependencies(path, tree, modules, source_roots) for path, tree in trees.items()}
        self.frequency = Counter(word for chunk in self.chunks for word in chunk.title | chunk.words)
        if commit_sha:
            self.provenance["commit_sha"] = commit_sha
        else:
            self.provenance["workspace_version"] = index_digest.hexdigest()
        self.provenance["index_truncated"] = self.truncated

    def search(self, query: str, limit: int = 6, *, include_dependencies=True, unique_files=False, path=None):
        words = _words(query[:8_000])
        if not words or limit < 1:
            return []
        exact = set(re.findall(r"[\w]+", query[:8_000].casefold()))
        weights = {word: math.log1p((len(self.chunks) + 1) / (self.frequency[word] + 1)) for word in words}

        def rank(chunk):
            symbol = chunk.symbol.rpartition(".")[2].casefold()
            return (10 if symbol and symbol in exact else 0) + sum(
                weights[word] * (4 if word in chunk.title else 1) for word in words & (chunk.title | chunk.words)
            )

        ranked = sorted(((rank(chunk), chunk) for chunk in self.chunks if path is None or chunk.path == path),
                        key=lambda item: (-item[0], not item[1].symbol, item[1].path, item[1].start, item[1].symbol))
        results = []
        selected = set()
        seed = next((chunk for score, chunk in ranked if score > 0), None)
        imports = self.dependencies.get(seed.path, {}) if seed and include_dependencies and limit >= 3 else {}
        referenced = set(re.findall(r"\b\w+\b", seed.text)) if imports else set()
        called = set(re.findall(r"\b(\w+)\s*\(", seed.text)) if imports else set()
        primary_limit = limit - 1 if imports else limit
        for score, chunk in ranked:
            key = chunk.path if unique_files else (chunk.path, chunk.start)
            if score <= 0 or len(results) >= primary_limit:
                break
            if key not in selected:
                results.append(chunk.evidence(self.provenance, "match"))
                selected.add(key)
        if len(results) < limit and imports:
            seen_paths = {row["path"] for row in results}
            candidates = ((score, chunk) for score, chunk in ranked if chunk.path in imports
                          and chunk.path not in seen_paths)

            def dependency_rank(item):
                score, chunk = item
                names = imports[chunk.path]
                relevant = names.keys() & referenced
                definitions = {names[name] for name in relevant if names[name]}
                return len(names.keys() & called), len(relevant), chunk.symbol in definitions, score

            candidate = max(candidates, key=dependency_rank, default=(None, None))[1]
            if candidate:
                results.append(candidate.evidence(self.provenance, "import", via=seed.path))
                selected.add(candidate.path if unique_files else (candidate.path, candidate.start))
        if len(results) < limit:
            for score, chunk in ranked:
                key = chunk.path if unique_files else (chunk.path, chunk.start)
                if score <= 0 or len(results) >= limit:
                    break
                if key not in selected:
                    results.append(chunk.evidence(self.provenance, "match"))
                    selected.add(key)
        return results


def search(root: Path, query: str, limit: int = 6):
    files = ((path.relative_to(root).as_posix(), path.read_bytes()) for path in source_files(root))
    return StructuralIndex(files, source="workspace").search(query, limit)
