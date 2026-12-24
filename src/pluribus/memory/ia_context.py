"""The general context of each IA in the memory: one file per IA, and what it learned day after day.

The file is the user's. Pluribus only adds lines to its last section, after the user agrees, and never
rewrites what is there.
"""

from __future__ import annotations

import re
from typing import Iterable

from pluribus.memory.service import MemoryDocument, area_label

LEARNED = "## Aprendido no dia a dia"
PLATFORMS = ("chatgpt", "claude", "gemini", "muse")
_FOLDERS = ("exportacoes ia", "contextos ia")


def is_context_folder(folder: str) -> bool:
    return area_label(folder).casefold().replace("õ", "o").replace("ç", "c") in _FOLDERS


def ia_contexts(documents: Iterable[MemoryDocument]) -> dict[str, MemoryDocument]:
    """platform -> its file, by name (claude.md)."""
    found = {}
    for document in documents:
        parts = document.relative_path.split("/")
        stem = parts[-1][:-3].casefold()
        if len(parts) == 2 and stem in PLATFORMS and is_context_folder(parts[0]):
            found[stem] = document
    return found


def _span(text: str) -> tuple[int, int] | None:
    """Where the lines of the learned section are."""
    match = re.search(rf"^{re.escape(LEARNED)}[ \t]*\r?$", text, re.MULTILINE)
    if match is None:
        return None
    after = re.search(r"^#{1,2} ", text[match.end():], re.MULTILINE)
    return match.end(), match.end() + after.start() if after else len(text)


def learned(text: str, limit: int = 1_800) -> str:
    """The newest lines, whole, up to `limit` characters."""
    span = _span(text)
    if span is None:
        return ""
    kept, size = [], 0
    for line in reversed([line.strip() for line in text[span[0]:span[1]].splitlines() if line.strip()]):
        size += len(line) + 1
        if size > limit:
            break
        kept.append(line)
    return "\n".join(reversed(kept))


def with_learned(text: str, lines: str) -> str:
    """The same text, with these lines at the end of the learned section (created when missing)."""
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = lines.strip().replace("\r\n", "\n").replace("\n", newline)
    span = _span(text)
    if span is None:
        gap = "" if text.endswith(newline * 2) else newline if text.endswith("\n") else newline * 2
        return f"{text}{gap}{LEARNED}{newline}{newline}{lines}{newline}"
    end = span[0] + len(text[span[0]:span[1]].rstrip())
    rest = text[end:]
    return text[:end] + (newline if end > span[0] else newline * 2) + lines + (rest if rest.strip() else newline)
