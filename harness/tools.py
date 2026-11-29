from __future__ import annotations

import difflib
import hashlib
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from harness.context import SOURCE_EXTENSIONS, search, version


class ReadCall(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Literal["read_file", "search_repo"]
    argument: str = Field(min_length=1, max_length=240)


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=240)
    old: str = Field(min_length=1, max_length=24_000)
    new: str = Field(max_length=24_000)


class PatchCall(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: str = Field(pattern="^[0-9a-f]{64}$")
    edits: list[Edit] = Field(min_length=1, max_length=4)


def source_path(root: Path, requested: str) -> Path:
    path = PurePosixPath(requested)
    if (path.is_absolute() or ":" in requested or "\\" in requested or ".." in path.parts
            or len(path.parts) < 2 or path.parts[0] not in {"src", "frontend"}
            or path.suffix not in SOURCE_EXTENSIONS):
        raise ValueError("Path is outside the code tool scope")
    target = root.joinpath(*path.parts)
    parents = target.relative_to(root).parts
    if (any(root.joinpath(*parents[:index]).is_symlink() for index in range(1, len(parents) + 1))
            or not target.resolve().is_relative_to(root.resolve()) or not target.is_file()
            or target.stat().st_size > 192_000):
        raise ValueError("Source file is unavailable")
    return target


def read(root: Path, call: ReadCall):
    if call.name == "search_repo":
        return search(root, call.argument, limit=4)
    target = source_path(root, call.argument)
    return {"path": call.argument, "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
            "text": target.read_text(encoding="utf-8")[:7500]}


def apply_patch(root: Path, patch: PatchCall) -> str:
    if patch.expected_version != version(root):
        raise ValueError("Patch expected a different workspace version")
    changes: dict[Path, tuple[str, str]] = {}
    for edit in patch.edits:
        target = source_path(root, edit.path)
        if target.suffix == ".md":
            raise ValueError("Only application code can be patched")
        before, current = changes.get(target, (None, None))
        if before is None:
            before = current = target.read_text(encoding="utf-8")
        if current.count(edit.old) != 1 or edit.old == edit.new:
            raise ValueError("Each patch requires one exact, changed source match")
        changes[target] = before, current.replace(edit.old, edit.new, 1)
    files = []
    for target, (before, after) in changes.items():
        if target.suffix == ".py":
            compile(after, target.name, "exec")
        path = target.relative_to(root).as_posix()
        files.extend(difflib.unified_diff(before.splitlines(), after.splitlines(), f"a/{path}", f"b/{path}", lineterm=""))
    for target, (_, after) in changes.items():
        target.write_text(after, encoding="utf-8", newline="\n")
    return "\n".join(files)
