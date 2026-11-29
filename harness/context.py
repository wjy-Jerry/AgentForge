from __future__ import annotations

import hashlib
import re
import sqlite3
from pathlib import Path

SOURCE_EXTENSIONS = {".py", ".html", ".js", ".css", ".md"}


def source_files(root: Path):
    for directory in ("src", "frontend"):
        base = root / directory
        if base.is_symlink():
            continue
        for path in sorted(base.rglob("*")):
            if (path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(root.resolve())
                    and path.suffix in SOURCE_EXTENSIONS and path.stat().st_size <= 192_000):
                yield path


def version(root: Path) -> str:
    digest = hashlib.sha256()
    for path in source_files(root):
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def search(root: Path, query: str, limit: int = 6) -> list[dict]:
    terms = list(dict.fromkeys(re.findall(r"\w+", query.lower())[:24]))
    if not terms:
        return []
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE VIRTUAL TABLE snippets USING fts5(path, lines UNINDEXED, text)")
        for path in source_files(root):
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            for start in range(0, len(lines), 24):
                db.execute("INSERT INTO snippets VALUES (?, ?, ?)", (
                    path.relative_to(root).as_posix(), f"{start + 1}-{min(start + 24, len(lines))}",
                    "\n".join(lines[start:start + 24])[:2600],
                ))
        rows = db.execute("SELECT path,lines,text FROM snippets WHERE snippets MATCH ? ORDER BY bm25(snippets) LIMIT ?",
                          (" OR ".join(f'"{term}"' for term in terms), limit)).fetchall()
        return [dict(zip(("path", "lines", "text"), row)) for row in rows]
    finally:
        db.close()
