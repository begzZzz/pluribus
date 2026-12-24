"""Brain index: what the memory holds, by area, with each area's protection level.

The index lists names and titles only, never content. It is what the CEO sees
when it decides which files each step needs. Protection levels are chosen by
the user per area:

- FREE: may be indicated by the CEO and sent, after the user's approval.
- CONFIRM: enters a package only when the user marks the file explicitly.
- LOCAL_ONLY: never leaves the PC; it is left out even of the index.

Fail-closed: an area the user has not classified is LOCAL_ONLY.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from pathlib import PurePosixPath
from typing import Mapping, Protocol

from pluribus.memory.service import MemoryDocument, area_label

ROOT_AREA = "Raiz"
MAX_TITLE_LENGTH = 120
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")


class AreaLevel(str, Enum):
    FREE = "free"
    CONFIRM = "confirm"
    LOCAL_ONLY = "local_only"


AREA_LEVEL_LABELS = {
    AreaLevel.FREE: "Livre",
    AreaLevel.CONFIRM: "Com confirmação",
    AreaLevel.LOCAL_ONLY: "Nunca sai do PC",
}
DEFAULT_AREA_LEVEL = AreaLevel.LOCAL_ONLY


class MemoryReader(Protocol):
    def documents(self) -> tuple[MemoryDocument, ...]: ...
    def read(self, relative_path: str) -> str: ...


@dataclass(frozen=True)
class BrainEntry:
    path: str
    area: str
    title: str
    level: AreaLevel
    is_primary_context: bool = False

    @property
    def area_label(self) -> str:
        return self.area if self.area == ROOT_AREA else area_label(self.area)

    @property
    def shareable(self) -> bool:
        return self.level is not AreaLevel.LOCAL_ONLY


@dataclass(frozen=True)
class BrainIndex:
    entries: tuple[BrainEntry, ...]
    problems: tuple[str, ...] = ()

    def get(self, path: str) -> BrainEntry | None:
        for entry in self.entries:
            if entry.path == path:
                return entry
        return None

    def shareable(self) -> tuple[BrainEntry, ...]:
        return tuple(entry for entry in self.entries if entry.shareable)

    def areas(self) -> tuple[str, ...]:
        seen: list[str] = []
        for entry in self.entries:
            if entry.area not in seen:
                seen.append(entry.area)
        return tuple(seen)

    def to_prompt_text(self) -> str:
        """Names and titles of shareable files, grouped by area. LOCAL_ONLY never appears."""
        lines: list[str] = []
        current = None
        for entry in self.shareable():
            if entry.area != current:
                current = entry.area
                lines.append(f"Área: {entry.area_label}")
            marker = " (contexto principal)" if entry.is_primary_context else ""
            lines.append(f"- {entry.path} — {entry.title}{marker}")
        return "\n".join(lines) if lines else "(nenhum arquivo disponível para compartilhar)"


def level_for(area: str, levels: Mapping[str, AreaLevel]) -> AreaLevel:
    level = levels.get(area)
    return level if type(level) is AreaLevel else DEFAULT_AREA_LEVEL


def clean_title(text: str) -> str:
    title = _CONTROL.sub(" ", text).strip().lstrip("#").strip()
    if len(title) > MAX_TITLE_LENGTH:
        title = title[: MAX_TITLE_LENGTH - 1].rstrip() + "…"
    return title


def extract_title(content: str, fallback: str) -> str:
    for line in content.splitlines()[:40]:
        stripped = line.strip()
        if stripped.startswith("# "):
            title = clean_title(stripped)
            if title:
                return title
    return clean_title(fallback) or fallback


def build_brain_index(memory: MemoryReader, levels: Mapping[str, AreaLevel]) -> BrainIndex:
    """Index the memory. LOCAL_ONLY files are listed for local use but never read."""
    entries: list[BrainEntry] = []
    problems: list[str] = []
    for document in memory.documents():
        area = document.category
        level = level_for(area, levels)
        stem = PurePosixPath(document.relative_path).stem
        if level is AreaLevel.LOCAL_ONLY:
            title = clean_title(stem) or stem
        else:
            try:
                title = extract_title(memory.read(document.relative_path), stem)
            except (OSError, UnicodeError, ValueError):
                # An unreadable file cannot be sent, so it is kept out of what is offered.
                problems.append(f"Arquivo ilegível fora do índice: {document.relative_path}")
                continue
        entries.append(BrainEntry(document.relative_path, area, title, level, document.is_primary_context))
    return BrainIndex(tuple(entries), tuple(problems))
