"""Apply exact, versioned text edits inside a disposable Python checkout."""
from __future__ import annotations

import ast
import difflib
import hashlib
import re
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from harness.repository import is_source_path, validate_repository_path

MAX_FILE = 192_000


class PatchValidationError(ValueError):
    """A rejected proposal with a stable code and no model text in its message."""

    def __init__(self, message, reason, path=None):
        super().__init__(message)
        self.reason = reason
        self.path = path


class PatchAnchorError(PatchValidationError):
    pass


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=230)
    operation: Literal["replace", "create", "delete"]
    old: str = Field(max_length=16000)
    new: str = Field(max_length=16000)


class ChangeSet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workspace_version: str = Field(pattern=r"^[0-9a-f]{64}$")
    edits: list[Edit] = Field(min_length=1, max_length=8)


def workspace_version(commit: str, changes: dict[str, str | None]) -> str:
    digest = hashlib.sha256(commit.encode())
    for path, value in sorted(changes.items()):
        digest.update(path.encode() + b"\0")
        digest.update(b"-" if value is None else b"+" + hashlib.sha256(value.encode()).digest())
    return digest.hexdigest()


def assert_editable(path: str, roots: tuple[str, ...]):
    try:
        validate_repository_path(path)
    except ValueError as error:
        raise PatchValidationError(str(error), "invalid_repository_path") from error
    file = PurePosixPath(path)
    if (not re.fullmatch(r"[a-zA-Z0-9_./-]+", path) or not is_source_path(path)
            or file.suffix != ".py" or any(part.casefold() in {"test", "tests"} for part in file.parts[:-1])
            or file.name.casefold().startswith("test_") or file.name.casefold().endswith("_test.py")
            or file.name.casefold() in {"setup.py", "conftest.py"}):
        raise PatchValidationError("Path is outside the editable Python source scope.", "protected_path", path)
    if not any(file.is_relative_to(root) for root in roots):
        raise PatchValidationError("Path is outside the editable Python source scope.", "outside_write_roots", path)


def content_at(base: Path, path: str, changes: dict[str, str | None]) -> str | None:
    if path in changes:
        return changes[path]
    source = base / path
    if source.is_file():
        return source.read_bytes().decode("utf-8")
    return None


def amend(base: Path, commit: str, changes: dict[str, str | None], proposal: ChangeSet, profile):
    if proposal.workspace_version != workspace_version(commit, changes):
        raise PatchAnchorError("The edit targets a stale workspace version.", "stale_workspace")
    revised = dict(changes)
    for edit in proposal.edits:
        assert_editable(edit.path, profile.write_roots)
        current = content_at(base, edit.path, revised)
        target = base / edit.path
        if target.is_dir() or any((base / parent).is_file() for parent in PurePosixPath(edit.path).parents):
            raise PatchValidationError("File edit conflicts with the original directory layout.",
                                       "path_layout_conflict", edit.path)
        if current is None and target.parent.is_dir() and any(
            entry.name.casefold() == target.name.casefold() for entry in target.parent.iterdir()
        ):
            raise PatchValidationError("File edit conflicts with a case-insensitive path.",
                                       "path_case_conflict", edit.path)
        if edit.operation == "replace":
            occurrences = current.count(edit.old) if current is not None and edit.old else 0
            if occurrences != 1 or edit.old == edit.new:
                reason = ("missing_anchor" if occurrences == 0 else "ambiguous_anchor" if occurrences > 1
                          else "unchanged_replacement")
                raise PatchAnchorError("Replacement requires exactly one matching, changed excerpt.", reason, edit.path)
            after = current.replace(edit.old, edit.new, 1)
        elif edit.operation == "create":
            if not profile.allow_create or current is not None or edit.old or not edit.new:
                raise PatchValidationError("Creation is unavailable for this path or profile.",
                                           "create_contract_rejected", edit.path)
            after = edit.new
        else:
            if not profile.allow_delete or current is None or edit.old != current or edit.new:
                raise PatchValidationError("Deletion needs an enabled policy and the exact complete prior text.",
                                           "delete_contract_rejected", edit.path)
            after = None
        if after is not None:
            if len(after.encode()) > MAX_FILE or "\x00" in after:
                raise PatchValidationError("Revised file is outside the text size limit.",
                                           "file_text_limit", edit.path)
            ast.parse(after, filename=edit.path)
        if after == content_at(base, edit.path, {}):
            revised.pop(edit.path, None)
        else:
            revised[edit.path] = after
    if len(revised) > 12 or sum(len(content.encode()) for content in revised.values() if content) > 640_000:
        raise PatchValidationError("Cumulative change budget exhausted.", "change_size_limit")
    spellings = {}
    for path in revised:
        for relative in (PurePosixPath(path), *PurePosixPath(path).parents):
            if spellings.setdefault(str(relative).casefold(), relative) != relative:
                raise PatchValidationError("Candidate contains a case-insensitive path collision.",
                                           "path_case_conflict", path)
    return revised


def git_patch(base: Path, changes: dict[str, str | None]) -> str:
    result = []
    for path, after in sorted(changes.items()):
        before = content_at(base, path, {})
        result.append(f"diff --git a/{path} b/{path}\n")
        if before is None:
            result.append("new file mode 100644\n")
        elif after is None:
            mode = "100755" if (base / path).stat().st_mode & 0o100 else "100644"
            result.append(f"deleted file mode {mode}\n")
        lines = difflib.unified_diff(
            (before or "").splitlines(keepends=True), (after or "").splitlines(keepends=True),
            "/dev/null" if before is None else f"a/{path}",
            "/dev/null" if after is None else f"b/{path}",
        )
        for line in lines:
            result.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    return "".join(result)
