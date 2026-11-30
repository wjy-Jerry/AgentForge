"""Local digest-addressed storage for validated runtime outputs."""
from __future__ import annotations

from contextlib import suppress
import hashlib
import os
from pathlib import Path
import re
import tempfile


class FileArtifacts:
    def __init__(self, directory: Path):
        self.directory = Path(directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)

    def put(self, content: bytes) -> str:
        digest = hashlib.sha256(content).hexdigest()
        target = self.directory / digest
        if target.exists() and self.read(digest) == content:
            return digest
        file = tempfile.NamedTemporaryFile(dir=self.directory, prefix='.artifact-', delete=False)
        path = Path(file.name)
        try:
            with file:
                file.write(content)
                file.flush()
                os.fsync(file.fileno())
            os.replace(path, target)
        finally:
            with suppress(FileNotFoundError):
                path.unlink()
        return digest

    def read(self, digest: str) -> bytes:
        if not re.fullmatch('[a-f0-9]{64}', digest):
            raise ValueError('Invalid artifact digest')
        content = (self.directory / digest).read_bytes()
        if hashlib.sha256(content).hexdigest() != digest:
            raise ValueError('Artifact digest mismatch')
        return content
