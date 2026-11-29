"""Bounded copies and portable archives of generated application files."""
import io
import os
import stat
import zipfile
from pathlib import Path


MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_APPLICATION_BYTES = 64 * 1024 * 1024
MAX_APPLICATION_FILES = 2048
ROOT_FILES = ("README.md", "code_manifest.json", "pytest.ini", "requirements.txt")
DIAGNOSTIC_FILES = ("benchmark_result.json", "quality_report.json")
SOURCE_TREES = {
    "src": {".py"},
    "frontend": {".html", ".css", ".js"},
    "tests/generated": {".py"},
}


def _file_status(path: Path):
    try:
        status = path.lstat()
    except FileNotFoundError:
        return None
    if getattr(status, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return None
    return status


def _is_directory(path: Path) -> bool:
    status = _file_status(path)
    return status is not None and stat.S_ISDIR(status.st_mode)


def _is_regular(status) -> bool:
    return status is not None and stat.S_ISREG(status.st_mode) and status.st_nlink == 1


def read_regular_file(path: Path, limit: int) -> bytes | None:
    status = _file_status(path)
    if not _is_regular(status):
        return None
    if status.st_size > limit:
        raise ValueError(f"File exceeds the {limit}-byte limit: {path.name}")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as handle:
        opened = os.fstat(handle.fileno())
        if not _is_regular(opened) or not os.path.samestat(status, opened):
            return None
        content = handle.read(limit + 1)
    if len(content) > limit:
        raise ValueError(f"File exceeds the {limit}-byte limit: {path.name}")
    return content


def _application_paths(root: Path, include_diagnostics: bool):
    names = ROOT_FILES + DIAGNOSTIC_FILES if include_diagnostics else ROOT_FILES
    yield from (root / name for name in names)
    for directory, extensions in SOURCE_TREES.items():
        base = root / directory
        if not all(_is_directory(parent) for parent in (base, base.parent)):
            continue
        for current, subdirs, files in os.walk(base):
            current = Path(current)
            subdirs[:] = [
                name for name in sorted(subdirs)
                if not name.startswith(".") and name != "__pycache__" and _is_directory(current / name)
            ]
            for name in sorted(files):
                path = current / name
                if not name.startswith(".") and path.suffix in extensions:
                    yield path


def application_contents(root: Path, *, include_diagnostics: bool = False):
    if not _is_directory(root):
        raise ValueError("Application root must be a regular directory")
    total = 0
    count = 0
    for path in _application_paths(root, include_diagnostics):
        relative = path.relative_to(root)
        if any(any(character in part for character in '<>:"\\|?*') for part in relative.parts):
            raise ValueError("Application contains a nonportable file path")
        content = read_regular_file(path, MAX_FILE_BYTES)
        if content is None:
            continue
        total += len(content)
        count += 1
        if total > MAX_APPLICATION_BYTES or count > MAX_APPLICATION_FILES:
            raise ValueError("Application exceeds the total size or file count limit")
        yield relative, content


def application_package(root: Path) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for relative, content in application_contents(root, include_diagnostics=True):
            archive.writestr(relative.as_posix(), content)
    return buffer.getvalue()
