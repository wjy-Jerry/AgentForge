import hashlib
import subprocess

import pytest

from harness.repository import MAX_FILE_BYTES, Repository


def test_read_large_committed_file_in_bounded_pages(tmp_path):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args]).decode().strip()

    git("init", "-q")
    data = b"# " + b"x" * 350000 + b"\n"
    path = tmp_path / "large.py"
    path.write_bytes(data)
    git("add", "large.py")
    git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "fixture")
    repo = Repository(tmp_path, git("rev-parse", "HEAD"))
    parts, cursor = [], 0
    while cursor is not None:
        block = repo.read("large.py", limit=1, offset=cursor)
        assert len(block["text"]) <= 9000 and block["digest"] == hashlib.sha256(data).hexdigest()
        parts.append(block["text"])
        cursor = block["next_offset"]
    assert "".join(parts) == data.decode().rstrip("\n")
    with pytest.raises(ValueError, match="portable repository scope"):
        repo.read("../large.py")
    path.write_bytes(b"#" * (MAX_FILE_BYTES + 1))
    git("add", "large.py")
    git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "oversize")
    with pytest.raises(ValueError, match="source import budget"):
        Repository(tmp_path, git("rev-parse", "HEAD"))
