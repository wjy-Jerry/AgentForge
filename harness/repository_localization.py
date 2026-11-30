"""Rank editable Python regions using the issue and public test evidence."""
from __future__ import annotations

import re
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from harness.repository_context import compact_observation
from harness.repository_patch import assert_editable

_PROBLEM_PATH = re.compile(r"(?<![\w./-])(?:[\w.-]+/)*[\w.-]+\.py\b")
_PYTEST_FRAME = re.compile(r"^\s*(?P<path>[^\s:]+\.py):(?P<line>[1-9]\d{0,5})(?::|\s|$)")
_PYTHON_FRAME = re.compile(r'^\s*File "(?P<path>[^"\r\n]+\.py)", line (?P<line>[1-9]\d{0,5})(?:,|\s|$)')
_FRAME_SYMBOL = re.compile(r"\bin\s+([a-zA-Z_]\w*(?:\.\w+)*)\s*$")


@dataclass
class _Location:
    signals: dict[str, int] = field(default_factory=dict)
    hit: dict | None = None
    frame: int | None = None
    frame_symbol: str = ""

    @property
    def score(self):
        return sum(self.signals.values())


def _allowed(path, roots):
    try:
        assert_editable(path, roots)
    except ValueError:
        return False
    return True


def _traceback_frames(report):
    diagnostic = report.get("diagnostic")
    if not isinstance(diagnostic, str):
        return []
    frames = []
    for line in diagnostic[-4000:].splitlines():
        match = _PYTEST_FRAME.match(line) or _PYTHON_FRAME.match(line)
        if match:
            path = match["path"].replace("\\", "/").removeprefix("/tmp/repository/").removeprefix("./")
            symbol = _FRAME_SYMBOL.search(line)
            frames.append((path, int(match["line"]), symbol[1][:80] if symbol else ""))
    # Python and pytest tracebacks normally list the innermost frame last.
    return list(reversed(frames[-12:]))


def _failing_test_paths(failures, paths):
    if not isinstance(failures, (list, tuple)):
        return []
    result = {}
    for failure in failures[:16]:
        if not isinstance(failure, str) or "::" not in failure:
            continue
        classname, name = failure[:256].split("::", 1)
        # Collection errors may have an empty JUnit classname and a module name.
        test = (classname or name).replace("\\", "/")
        if test in paths:
            result[test] = None
            continue
        # Pytest's JUnit classname can include a test class after the module.
        parts = test.split(".")
        for end in range(len(parts), 0, -1):
            guessed = "/".join(parts[:end]) + ".py"
            if guessed in paths:
                result[guessed] = None
                break
    return list(result)


def _excerpt(repo, location, path, issue):
    hit = location.hit
    if location.frame is not None:
        line = location.frame
        row = repo.read(path, start=max(1, line - 8), limit=25)
        if line <= row["total_lines"]:
            prefix = row["text"].splitlines(keepends=True)[:line - row["start"]]
            if sum(map(len, prefix)) > 750:
                row = repo.read(path, start=line, limit=16)
            symbol = hit["symbol"] if hit and hit["start"] <= line <= hit["end"] else location.frame_symbol
            return {**row, "symbol": symbol, "frame_line": line}
    return hit or repo.locate(path, issue)


def localize_repository(repo, issue: str, *, write_roots: tuple[str, ...],
                        public_tests: Mapping | None = None, limit: int = 5) -> list[dict]:
    """Prioritize source paths, exact symbols, public frames and one-hop imports.

    The caller supplies only public verification data. Results carry Git provenance
    and controller signals, without copying trace text or failed assertion values.
    """
    if not 1 <= limit <= 8:
        raise ValueError("Localization is limited to 1–8 source regions")
    issue = issue[:6000]
    paths = set(repo.files)
    allowed = {path for path in paths if _allowed(path, write_roots)}
    locations = {}

    def mark(path, reason, weight, *, hit=None, line=None, frame_symbol=""):
        if path not in allowed:
            return
        location = locations.setdefault(path, _Location())
        location.signals[reason] = max(location.signals.get(reason, 0), weight)
        if hit and location.hit is None:
            location.hit = hit
        if line and location.frame is None:
            location.frame = line
            location.frame_symbol = frame_symbol

    for path in dict.fromkeys(_PROBLEM_PATH.findall(issue)):
        if path in allowed:
            mark(path, "issue_path", 48)
        elif "/" not in path:
            aliases = [candidate for candidate in allowed if PurePosixPath(candidate).name == path]
            if len(aliases) == 1:
                mark(aliases[0], "issue_basename", 25)

    report = public_tests if public_tests is not None else {}
    frames = _traceback_frames(report)
    checked_lines = {}
    for rank, (path, line, symbol) in enumerate(frames):
        # Also bound this read by the pinned source. Candidate-only frames can move
        # beyond the base source after an insertion.
        if path not in allowed:
            continue
        if path not in checked_lines:
            checked_lines[path] = repo.read(path, limit=1)["total_lines"]
        if line <= checked_lines[path]:
            mark(path, "public_traceback", 96 - rank, line=line, frame_symbol=symbol)
    for path in _failing_test_paths(report.get("failures"), paths)[:4]:
        for dependency in repo.dependencies(path)["imports"][:8]:
            mark(dependency, "imported_by_failing_test", 18)

    query_symbols = set(re.findall(r"\b\w+\b", issue.casefold()))
    for rank, hit in enumerate(repo.search(issue, limit=10)):
        symbol = hit["symbol"].rpartition(".")[2].casefold()
        score = max(1, 12 - rank)
        if hit["relation"] == "import":
            mark(hit["path"], "ast_import", score, hit=hit)
        else:
            mark(hit["path"], "ast_search", score, hit=hit)
            if symbol and symbol in query_symbols:
                mark(hit["path"], "issue_symbol", 20)

    try:
        lexical = repo.search(issue, limit=8, method="fts5")
    except sqlite3.OperationalError as error:
        if "no such module: fts5" not in str(error).casefold():
            raise
        lexical = []
    for rank, hit in enumerate(lexical):
        mark(hit["path"], "fts5_search", 8 - rank, hit=hit)

    def ordering(item):
        path, location = item
        return -location.signals.get("public_traceback", 0), -location.score, path

    seeds = sorted(locations.items(), key=ordering)[:2]
    for path, location in seeds:
        if location.score < 20:
            continue
        for dependency in repo.dependencies(path)["imports"][:4]:
            mark(dependency, "imported_by_suspect", 5)

    result = []
    for rank, (path, location) in enumerate(sorted(locations.items(), key=ordering)[:limit], start=1):
        row = _excerpt(repo, location, path, issue)
        result.append(compact_observation({**row, "relation": "match", "lines": f"{row['start']}-{row['end']}",
                                            "rank": rank, "score": location.score,
                                            "signals": sorted(location.signals)}, 1600))
    return result
