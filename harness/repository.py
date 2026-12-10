"""Read-only, commit-pinned import for portable Python repository tasks."""
from __future__ import annotations

import hashlib
import io
import os
import re
import sqlite3
import stat
import subprocess
import unicodedata
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from itertools import islice
from pathlib import Path, PurePosixPath

from harness.structural_context import MAX_SOURCE_BYTES, StructuralIndex

MAX_FILES = 800
MAX_PROFILE_FILES = 1_200
MAX_FILE_BYTES = 512 * 1024
_CONFIG = frozenset({
    "pyproject.toml", "pytest.ini", "setup.cfg", "setup.py", "tox.ini", "requirements.txt",
    "requirements-dev.txt", ".coveragerc", ".flake8",
})
_EXTENSIONS = frozenset({".py", ".pyi", ".md", ".rst", ".toml", ".cfg", ".ini", ".txt", ".yaml", ".yml"})
_EXCLUDED_DIRS = frozenset({"node_modules", "vendor", "venv", "build", "dist", "__pycache__"})
_CREDENTIAL_NAMES = re.compile(r"(?:^|[._ -])(?:secret[s]?|credential[s]?|password[s]?|token[s]?|"
                               r"api[._ -]?key[s]?|private[._ -]?key[s]?)(?:$|[._ -])", re.I)
_DEVICE = re.compile(r"^(?:CON|PRN|AUX|NUL|(?:COM|LPT)[1-9¹²³])(?:\.|$)", re.I)
_COMMIT = re.compile(r"[0-9a-f]{40}")
_BLOB = re.compile(r"[0-9a-f]{40}")


@dataclass(frozen=True)
class ImportedFile:
    blob: str
    raw: bytes
    digest: str


def validate_repository_path(path: str) -> PurePosixPath:
    parts = path.split("/")
    if (not path or len(path) > 220 or len(parts) > 32 or any(
        not part or part in {".", ".."} or part.endswith((".", " ")) or _DEVICE.match(part)
        or any(char in '\\:<>"|?*' or unicodedata.category(char).startswith("C") for char in part)
        for part in parts
    )):
        raise ValueError("Path is outside the portable repository scope")
    return PurePosixPath(*parts)


def is_source_path(path: str) -> bool:
    relative = validate_repository_path(path)
    parts = [part.casefold() for part in relative.parts]
    name = parts[-1]
    if any(part in _EXCLUDED_DIRS or part.startswith(".") for part in parts[:-1]):
        return False
    if name in _CONFIG:
        return True
    if name.startswith(".") or any(_CREDENTIAL_NAMES.search(part) for part in parts):
        return False
    if name in {"license", "copying", "notice"}:
        return True
    suffix = relative.suffix.casefold()
    return suffix in _EXTENSIONS or (
        suffix in {".csv", ".json", ".jsonl"} and ("tests" in parts[:-1] or "test" in parts[:-1])
    )


def _is_reparse(path: Path) -> bool:
    metadata = path.lstat()
    return path.is_symlink() or bool(getattr(metadata, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _is_test(path: str) -> bool:
    name = PurePosixPath(path).name
    return name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py")


class Repository:
    """Read a bounded local Git tree without checkout, filters, hooks or working-tree contents."""

    def __init__(self, source: Path, commit: str, *, file_limit: int = MAX_FILES):
        if _COMMIT.fullmatch(commit) is None:
            raise ValueError("Import requires a full lowercase SHA-1 Git commit ID")
        if not 1 <= file_limit <= MAX_PROFILE_FILES:
            raise ValueError("Repository source file limit is outside the supported range")
        self.file_limit = file_limit
        self.source = Path(source).resolve(strict=True)
        dot_git = self.source / ".git"
        if dot_git.is_dir() and not _is_reparse(dot_git):
            self._git_dir = dot_git
        elif (self.source / "HEAD").is_file() and (self.source / "objects").is_dir():
            self._git_dir = self.source
        else:
            raise ValueError("Import requires a local Git checkout or bare Git directory")
        if self._git("cat-file", "-t", commit) != b"commit\n":
            raise ValueError("Import requires a Git commit object")
        self.commit = commit
        self._entries = self._load_files()
        self.files = tuple(self._entries)
        self._index = StructuralIndex(
            ((path, entry.raw) for path, entry in self._entries.items()),
            source="git", commit_sha=commit, source_roots=() if "src/__init__.py" in self._entries else ("src",),
        )
        self._symbols = {}
        for chunk in self._index.chunks:
            if chunk.symbol:
                self._symbols.setdefault(chunk.path, []).append((chunk.symbol, chunk.start))

    def _git(self, *arguments: str, input_data: bytes | None = None) -> bytes:
        names = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "LANG"}
        env = {key: value for key, value in os.environ.items() if key.upper() in names}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_NO_REPLACE_OBJECTS="1",
                   GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0")
        try:
            return subprocess.run(
                ["git", f"--git-dir={self._git_dir}", "-c", "protocol.allow=never", "-c", "core.longpaths=true",
                 *arguments],
                input=input_data, capture_output=True, timeout=15, check=True, env=env,
            ).stdout
        except (subprocess.SubprocessError, OSError) as error:
            raise ValueError("Could not read the requested Git object") from error

    def _load_files(self) -> dict[str, ImportedFile]:
        table = self._git("ls-tree", "-rlz", self.commit)
        if len(table) > 2_000_000:
            raise ValueError("Repository tree exceeds its import metadata budget")
        selected = []
        spelling = {}
        total = 0
        for record in table.split(b"\0"):
            if not record:
                continue
            header, path = record.decode("utf-8").split("\t", 1)
            mode, kind, blob, size = header.split()
            relative = validate_repository_path(path)
            if mode not in {"100644", "100755"} or kind != "blob" or _BLOB.fullmatch(blob) is None:
                raise ValueError("Repository contains an unsupported Git entry (link or submodule)")
            if not is_source_path(path):
                continue
            for parent in (*relative.parents[:-1], relative):
                item = parent.as_posix()
                folded = unicodedata.normalize("NFC", item).casefold()
                if spelling.setdefault(folded, item) != item:
                    raise ValueError("Repository has a case or Unicode path collision")
            size = int(size)
            total += size
            if len(selected) >= self.file_limit or size > MAX_FILE_BYTES or total > MAX_SOURCE_BYTES:
                raise ValueError("Repository exceeds its source import budget")
            selected.append((path, blob, size))
        result = {}
        pending = iter(sorted(selected))
        while batch := list(islice(pending, 16)):
            requests = "".join(f"{blob}\n" for _, blob, _ in batch).encode("ascii")
            stream = io.BytesIO(self._git("cat-file", "--batch", input_data=requests))
            for path, blob, size in batch:
                if stream.readline() != f"{blob} blob {size}\n".encode("ascii"):
                    raise ValueError("Unexpected Git object header")
                raw = stream.read(size)
                if len(raw) != size or stream.read(1) != b"\n":
                    raise ValueError("Unexpected Git object length")
                if b"\0" in raw:
                    raise ValueError("Repository has a binary file in the supported source scope")
                try:
                    raw.decode("utf-8")
                except UnicodeDecodeError as error:
                    raise ValueError("The supported source scope requires UTF-8 text") from error
                result[path] = ImportedFile(blob=blob, raw=raw, digest=hashlib.sha256(raw).hexdigest())
        if not any(path.endswith(".py") for path in result):
            raise ValueError("The supported repository scope requires Python sources")
        return result

    def snapshot(self, destination: Path) -> Path:
        destination = Path(destination)
        if destination.is_symlink() or (destination.exists() and _is_reparse(destination)):
            raise ValueError("Snapshot destination cannot be a link")
        destination = destination.resolve()
        if destination.is_relative_to(self.source):
            raise ValueError("Snapshot destination must be outside the imported repository")
        destination.mkdir(parents=True, exist_ok=True)
        if any(destination.iterdir()):
            raise ValueError("Snapshot destination must be empty")
        for path, file in self._entries.items():
            target = destination.joinpath(*PurePosixPath(path).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(file.raw)
        return destination

    def _file(self, path: str) -> ImportedFile:
        validate_repository_path(path)
        try:
            return self._entries[path]
        except KeyError as error:
            raise ValueError("Path is outside the imported source snapshot") from error

    def read(self, relative_path: str, start: int = 1, limit: int = 80, offset: int = 0) -> dict:
        if not 1 <= start <= MAX_FILE_BYTES + 1 or not 1 <= limit <= 140 or not 0 <= offset <= MAX_FILE_BYTES:
            raise ValueError("Invalid line range for repository read")
        file = self._file(relative_path)
        lines = file.raw.decode("utf-8").splitlines()
        selected = lines[start - 1:start + limit - 1]
        view = "\n".join(selected)
        end_offset = min(offset + 9000, len(view))
        return {
            "path": relative_path, "source": "git", "commit_sha": self.commit, "blob": file.blob,
            "digest": file.digest, "start": start, "end": start + len(selected) - 1,
            "total_lines": len(lines), "text": view[offset:end_offset], "truncated": end_offset < len(view),
            "next_offset": end_offset if end_offset < len(view) else None,
        }

    def dependencies(self, relative_path: str) -> dict:
        self._file(relative_path)
        imports = self._index.dependencies.get(relative_path, {})
        related = [name for name, edges in self._index.dependencies.items() if relative_path in edges]
        return {"path": relative_path, "commit_sha": self.commit, "imports": sorted(imports)[:30],
                "imported_by": sorted(related)[:30], "truncated": len(imports) > 30 or len(related) > 30}

    def locate(self, relative_path: str, query: str) -> dict:
        """Keep complete small files and find a stable AST anchor in larger Python files."""
        header = self.read(relative_path, limit=72)
        if header["total_lines"] <= 72:
            return header
        rows = self._index.search(query, limit=1, include_dependencies=False, path=relative_path)
        if not rows:
            return header
        hit = rows[0]
        evidence = self.read(relative_path, start=max(1, hit["start"] - 3), limit=46)
        return {**evidence, "symbol": hit["symbol"]}

    def overview(self) -> dict:
        top_level = Counter(path.split("/")[0] if "/" in path else "." for path in self.files)
        tests = [path for path in self.files if _is_test(path)]
        config = [path for path in self.files if PurePosixPath(path).name.casefold() in _CONFIG]
        symbol_files = [{"path": path, "symbols": [
            {"name": name, "line": line} for name, line in definitions[:6]
        ], "imports": sorted(self._index.dependencies.get(path, {}))[:6]}
            for path, definitions in self._symbols.items()]
        return {
            "commit_sha": self.commit, "files": len(self.files), "source_bytes": sum(
                len(file.raw) for file in self._entries.values()), "top_level": dict(top_level.most_common(32)),
            "tests": tests[:40], "configs": config[:30], "modules": symbol_files[:40],
            "test_entrypoint": "pytest" if any(PurePosixPath(path).name != "conftest.py" for path in tests) else None,
            "capability": "static Python AST and local imports; runtime, external and dynamic imports unresolved",
            "truncated": len(top_level) > 32 or len(tests) > 40 or len(config) > 30 or len(symbol_files) > 40
            or any(len(symbols) > 6 for symbols in self._symbols.values()),
        }

    def search(self, query: str, limit: int = 6, *, method: str = "structural") -> list[dict]:
        if not 1 <= limit <= 12:
            raise ValueError("Repository search is limited to 1–12 matches")
        query = query[:8000]
        if method == "structural":
            return self._index.search(query, limit, unique_files=True)
        if method != "fts5":
            raise ValueError("Unknown repository search method")
        terms = list(dict.fromkeys(re.findall(r"\w+", query.casefold())[:24]))
        if not terms:
            return []
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE VIRTUAL TABLE snippets USING fts5(idx UNINDEXED, path, symbol, text)")
            db.executemany("INSERT INTO snippets VALUES (?, ?, ?, ?)",
                           ((i, chunk.path, chunk.symbol, chunk.text) for i, chunk in enumerate(self._index.chunks)))
            rows = db.execute("SELECT idx FROM snippets WHERE snippets MATCH ? "
                              "ORDER BY bm25(snippets,0,2,5,1),idx LIMIT ?",
                              (" OR ".join(f'"{term}"' for term in terms), limit))
            return [self._index.chunks[index].evidence(self._index.provenance, "match") for index, in rows]
