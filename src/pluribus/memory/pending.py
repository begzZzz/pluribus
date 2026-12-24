"""What in the Inbox really waits for the user (1.0). An empty note, ready to receive captures, does not.

"Já revisei" is remembered in the data folder of the app, never in the memory: the document stays as it is,
and comes back to the list if it changes.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from html import unescape
from pathlib import Path, PurePath

from pluribus.files import write_atomic
from pluribus.memory.service import MemoryService

log = logging.getLogger(__name__)
_BOX = re.compile(r"^## Capturas[ \t]*\r?$", re.M | re.I)
_NOTHING = re.compile(r"^(?:nenhuma?\b[^\n]*|\(?vazi[oa]\)?\.?)?$", re.I)
_PAGE = re.compile(r"<title>(.*?)</title>", re.I | re.S)


@dataclass(frozen=True)
class Pending:
    path: str
    title: str
    digest: str


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def document_title(path: str, text: str) -> str:
    """Words for a person: the title of the document, of the page saved in it, or the name of the file."""
    first = next((line.strip() for line in text.splitlines()[:40] if line.strip().startswith("# ")), "")[2:].strip()
    if first.startswith("<") or (not first and "<!doctype" in text[:600].lower()):
        page = _PAGE.search(text)
        first = " ".join(unescape(page.group(1)).split()) + " (página)" if page else ""
    if not first:
        first = re.sub(r"^pluribus-\d{4}-\d{2}-\d{2}-", "", PurePath(path).stem)
    return first if len(first) <= 90 else first[:89].rstrip() + "…"


def is_empty_box(text: str) -> bool:
    """A note that only receives captures, with none in it."""
    box = _BOX.search(text)
    return box is not None and _NOTHING.match(text[box.end():].strip()) is not None


class Reviewed:
    """path -> the content the user said is settled."""

    def __init__(self, file: Path | None = None) -> None:
        self._file, self._known = file, {}
        if file is not None:
            try:
                raw = json.loads(file.read_text(encoding="utf-8"))
                self._known = {path: digest for path, digest in raw.items() if type(path) is str and type(digest) is str}
            except (OSError, ValueError, AttributeError):
                pass

    def has(self, item: Pending) -> bool:
        return self._known.get(item.path) == item.digest

    def mark(self, item: Pending, done: bool = True) -> None:
        if done:
            self._known[item.path] = item.digest
        else:
            self._known.pop(item.path, None)
        if self._file is not None:
            try:
                write_atomic(self._file, json.dumps(self._known, ensure_ascii=False, indent=1).encode("utf-8"), ".inbox-")
            except OSError:
                log.exception("Revisão da Inbox não guardada")


def pending_items(memory: MemoryService, reviewed: Reviewed | None = None) -> tuple[Pending, ...]:
    if not memory.configured:
        return ()
    found = []
    for document in memory.inbox_documents():
        try:
            text = memory.read(document.relative_path)
        except (OSError, UnicodeError, ValueError):
            text = ""           # it exists and cannot be read: the user should know
        item = Pending(document.relative_path, document_title(document.relative_path, text), _digest(text))
        if not is_empty_box(text) and not (reviewed is not None and reviewed.has(item)):
            found.append(item)
    return tuple(found)
