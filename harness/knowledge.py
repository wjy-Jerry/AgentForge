from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path, PurePosixPath

from app.config import ROOT_DIR

_CODE_ROOTS = {"app", "harness", "evaluation", "scripts", "prompts", "ui", "web"}
_EXTENSIONS = {".py", ".ts", ".tsx", ".js", ".md", ".css"}


def _git(repo: Path, *args: str):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, timeout=20).stdout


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
            entries = _git(self.repo, "ls-tree", "-rz", commit).decode("utf-8").split("\0")
            for entry in filter(None, entries):
                attributes, name = entry.split("\t", 1)
                mode, kind, blob = attributes.split()
                path = PurePosixPath(name)
                if (kind != "blob" or mode not in {"100644", "100755"} or path.parts[0] not in _CODE_ROOTS
                        or path.suffix not in _EXTENSIONS or any(part.startswith(".") for part in path.parts)):
                    continue
                if int(_git(self.repo, "cat-file", "-s", blob)) > 192_000:
                    continue
                raw = _git(self.repo, "cat-file", "blob", blob)
                digest = hashlib.sha256(raw).hexdigest()
                rows = _chunks(name, raw.decode("utf-8", errors="replace"))
                db.executemany("INSERT INTO code VALUES (?,?,?,?,?,?,?)",
                               ((commit, name, symbol, start, end, digest, text) for symbol, start, end, text in rows))
                files += 1
            db.execute("INSERT INTO indexed VALUES (?,?)", (commit, files))
            return commit, files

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
