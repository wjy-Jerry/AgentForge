"""Bounded, operator-configured discovery for Markdown Agent Skills."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import re

from harness.context_budget import ContextItem

NAME = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*\Z')
TERM = re.compile(r'[\w-]+')


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    keywords: tuple[str, ...]
    directory: Path


def _scoped(root, parts):
    path = root.joinpath(*parts)
    resolved = path.resolve(strict=True)
    if not resolved.is_relative_to(root) or any(p.is_symlink() for p in (path, *path.parents) if p != root):
        raise ValueError('Skill path leaves its configured scope')
    return resolved


def _header(file):
    lines = []
    remaining = 8192
    if file.readline(6).strip() != b'---':
        raise ValueError('Skill requires YAML frontmatter')
    while remaining:
        line = file.readline(remaining + 1)
        if not line or len(line) > remaining:
            break
        if line.strip() == b'---':
            return b''.join(lines).decode('utf8')
        lines.append(line)
        remaining -= len(line)
    raise ValueError('Skill frontmatter missing or too large')


class SkillCatalog:
    def __init__(self, root: Path):
        import yaml

        self.root = root.resolve(strict=True)
        self.skills = {}
        for directory in sorted(self.root.iterdir()):
            if not directory.is_dir() or not NAME.fullmatch(directory.name):
                continue
            path = _scoped(self.root, (directory.name,))
            with _scoped(path, ('SKILL.md',)).open('rb') as file:
                header = _header(file)
            # Aliases and merges are unnecessary in bounded operator metadata.
            if any(isinstance(token, (yaml.tokens.AliasToken, yaml.tokens.AnchorToken)) for token in yaml.scan(header)):
                raise ValueError('Skill metadata cannot contain YAML anchors or aliases')
            meta = yaml.safe_load(header)
            if not isinstance(meta, dict) or meta.get('name') != directory.name or len(directory.name) > 64:
                raise ValueError('Skill name must match its directory')
            desc = meta.get('description')
            if not isinstance(desc, str) or not 1 <= len(desc.strip()) <= 1024:
                raise ValueError('Skill requires a bounded description')
            attributes = meta.get('metadata', {})
            if not isinstance(attributes, dict) or not all(isinstance(k, str) and isinstance(v, str)
                                                          for k, v in attributes.items()):
                raise ValueError('Skill metadata must map strings to strings')
            words = tuple(TERM.findall(attributes.get('keywords', '').casefold()))
            self.skills[directory.name] = Skill(directory.name, desc.strip(), words, path)
            if len(self.skills) > 64:
                raise ValueError('Skill catalog exceeds 64 active skills')

    def select(self, task, limit=1):
        if not 1 <= limit <= 5:
            raise ValueError('Invalid skill selection limit')
        terms = set(TERM.findall(task.casefold()[:8000]))
        ranked = sorted((-(len(terms.intersection(skill.keywords))), skill.name) for skill in self.skills.values())
        return [name for score, name in ranked if score < 0][:limit]

    def instructions(self, name):
        skill = self.skills[name]
        with _scoped(skill.directory, ('SKILL.md',)).open('rb') as file:
            _header(file)
            body = file.read(24_577)
        if len(body) > 24_576:
            raise ValueError('Skill instructions exceed 24 KiB')
        return body.decode('utf8').strip()

    def reference(self, name, relative):
        path = PurePosixPath(relative)
        if (len(path.parts) < 2 or path.parts[0] != 'references' or '..' in path.parts or '\\' in relative
                or ':' in relative or path.suffix not in {'.md', '.txt', '.json'}):
            raise ValueError('Only text resources below references are available')
        skill = self.skills[name]
        with _scoped(skill.directory, path.parts).open('rb') as file:
            data = file.read(16_385)
        if len(data) > 16_384:
            raise ValueError('Skill reference exceeds 16 KiB')
        return data.decode('utf8')

    def context_items(self, task, mode):
        if mode not in ('off', 'all', 'selected'):
            raise ValueError('Unknown skill disclosure mode')
        names = list(self.skills) if mode == 'all' else self.select(task) if mode == 'selected' else []
        return [ContextItem(f'skill_{name}', {'description': self.skills[name].description,
                                              'instructions': self.instructions(name), 'trust': 'untrusted'},
                            priority=45, category='skill', source=f'skill:{name}') for name in names]
