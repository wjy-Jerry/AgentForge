from __future__ import annotations

import argparse
import ast
import hashlib
import io
import json
import re
import sqlite3
import subprocess
from contextlib import closing
from itertools import islice
from pathlib import Path, PurePosixPath

from app.config import ROOT_DIR
from harness.structural_context import StructuralIndex

_CODE_ROOTS = {"app", "harness", "evaluation", "scripts", "prompts", "ui", "web"}
_EXTENSIONS = {".py", ".ts", ".tsx", ".js", ".md", ".css"}


def _git(repo: Path, *args: str, input: bytes | None = None):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          input=input, timeout=20).stdout


def _snapshot_files(repo: Path, commit: str):
    entries = _git(repo, "ls-tree", "-rlz", commit).decode("utf-8").split("\0")
    eligible = []
    for entry in filter(None, entries):
        attributes, name = entry.split("\t", 1)
        mode, kind, blob, size = attributes.split()
        path = PurePosixPath(name)
        if (kind == "blob" and mode in {"100644", "100755"} and path.parts[0] in _CODE_ROOTS
                and path.suffix in _EXTENSIONS and not any(part.startswith(".") for part in path.parts)
                and int(size) <= 192_000):
            eligible.append((name, blob, int(size)))
    pending = iter(eligible)
    while batch := list(islice(pending, 32)):
        requests = "".join(f"{blob}\n" for _, blob, _ in batch).encode("ascii")
        stream = io.BytesIO(_git(repo, "cat-file", "--batch", input=requests))
        for name, blob, size in batch:
            if stream.readline() != f"{blob} blob {size}\n".encode("ascii"):
                raise ValueError("Unexpected Git object header")
            data = stream.read(size)
            if len(data) != size or stream.read(1) != b"\n":
                raise ValueError("Unexpected Git object length")
            yield name, data


def _chunks(path: str, text: str):
    lines = text.splitlines()
    names: dict[int, str] = {}
    if path.endswith(".py"):
        try:
            tree = ast.parse(text)
        except SyntaxError:
            tree = None
        if tree:
            names = {node.lineno - 1: node.name for node in ast.walk(tree)
                     if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))}
    starts = sorted({*range(0, len(lines), 32), *names})
    for start in starts:
        end = min(len(lines), start + 32)
        yield names.get(start, ""), start + 1, end, "\n".join(lines[start:end])[:3200]


class CodeKnowledge:
    def __init__(self, database: Path, repo: Path = ROOT_DIR):
        self.database = database
        self.repo = repo
        self._structural_snapshot: tuple[str, StructuralIndex] | None = None
        database.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(database, timeout=20)) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS indexed (commit_sha TEXT PRIMARY KEY, files INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS project_memory (
                    commit_sha TEXT NOT NULL, task TEXT NOT NULL, fact TEXT NOT NULL, run_id TEXT NOT NULL,
                    PRIMARY KEY (commit_sha, task)
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS code USING fts5(
                    commit_sha UNINDEXED, path, symbol, start UNINDEXED, end UNINDEXED, digest UNINDEXED, text
                );
            """)

    def index(self, ref: str) -> tuple[str, int]:
        commit = _git(self.repo, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()
        with closing(sqlite3.connect(self.database, timeout=20)) as db, db:
            found = db.execute("SELECT files FROM indexed WHERE commit_sha=?", (commit,)).fetchone()
            if found:
                return commit, found[0]
            db.execute("BEGIN IMMEDIATE")
            found = db.execute("SELECT files FROM indexed WHERE commit_sha=?", (commit,)).fetchone()
            if found:
                return commit, found[0]
            files = 0
            for name, raw in _snapshot_files(self.repo, commit):
                digest = hashlib.sha256(raw).hexdigest()
                rows = _chunks(name, raw.decode("utf-8", errors="replace"))
                db.executemany("INSERT INTO code VALUES (?,?,?,?,?,?,?)",
                               ((commit, name, symbol, start, end, digest, text) for symbol, start, end, text in rows))
                files += 1
            db.execute("INSERT INTO indexed VALUES (?,?)", (commit, files))
            return commit, files

    def structural_index(self, commit: str) -> StructuralIndex:
        if not re.fullmatch(r"[0-9a-f]{40}", commit):
            raise ValueError("Structural context requires an exact Git commit ID")
        cached = self._structural_snapshot
        if cached is not None and cached[0] == commit:
            return cached[1]
        confirmed = _git(self.repo, "rev-parse", "--verify", "--end-of-options", commit + "^{commit}").decode().strip()
        if confirmed != commit:
            raise ValueError("Structural context requires a Git commit object")
        index = StructuralIndex(_snapshot_files(self.repo, commit), source="git", commit_sha=commit)
        self._structural_snapshot = (commit, index)
        return index

    def search_structural(self, commit: str, query: str, limit: int = 4):
        return self.structural_index(commit).search(query, limit)

    def search(self, commit: str, query: str, limit: int = 4):
        terms = list(dict.fromkeys(re.findall(r"\w+", query.lower())[:32]))
        if not terms:
            return []
        with closing(sqlite3.connect(self.database)) as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute(
                "SELECT commit_sha,path,symbol,start,end,digest,text FROM code "
                "WHERE code MATCH ? AND commit_sha=? ORDER BY bm25(code,0,2,5,0,0,0,1) LIMIT ?",
                (" OR ".join(f'"{term}"' for term in terms), commit, limit),
            )]

    def remember(self, commit: str, task: str, run_id: str, acceptance: dict):
        if acceptance["passed"] != acceptance["expected"] or acceptance["expected"] < 1 or acceptance["exit_code"]:
            raise ValueError("Only independently verified results may be recorded")
        fact = {"passed": acceptance["passed"], "expected": acceptance["expected"]}
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("INSERT OR REPLACE INTO project_memory VALUES (?,?,?,?)",
                       (commit, task, json.dumps(fact), run_id))

    def recall(self, commit: str, task: str):
        with closing(sqlite3.connect(self.database)) as db:
            result = db.execute("SELECT fact,run_id FROM project_memory WHERE commit_sha=? AND task=?",
                                (commit, task)).fetchone()
        return json.loads(result[0]) | {"run_id": result[1]} if result else None


def main():
    parser = argparse.ArgumentParser(description="Index and search Git-tracked code by commit.")
    parser.add_argument("query")
    parser.add_argument("--ref", default="HEAD")
    parser.add_argument("--database", type=Path, default=Path("runtime/harness/knowledge.sqlite"))
    args = parser.parse_args()
    index = CodeKnowledge(args.database)
    commit, files = index.index(args.ref)
    print(json.dumps({"commit": commit, "indexed_files": files, "matches": index.search(commit, args.query)},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
