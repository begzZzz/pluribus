"""The only write Pluribus does in the user's memory: a NEW note in the Inbox, on request.

Rules (0.6e, authorized by the user):
- only when the user asks and approves the text they reviewed;
- only inside the memory's existing Inbox folder (never created, never a symlink);
- new files every time: an existing file is never overwritten or changed;
- the text passes the same sensitive-data check as the requests; findings need the
  user's acknowledgement;
- the demand's images go along only if their reference (pluribus:imagem-N) is still
  in the reviewed text; they are written as new PNG files next to the note;
- size is capped.
The memory's own review flow then takes over (the Inbox is reviewed by the user).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Sequence

from pluribus.memory.service import MemoryService
from pluribus.orchestration.sensitive import SensitiveFinding, find_sensitive

MAX_NOTE_CHARS = 400_000
MAX_NOTE_IMAGES = 10
MAX_IMAGE_BYTES = 20 * 1024 * 1024
NOTE_PREFIX = "pluribus"
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_MARKER = re.compile(r"\(pluribus:imagem-(\d+)\)")


class NoteRefused(RuntimeError):
    """The note cannot be written (no Inbox, unsafe path, empty or too large)."""


class SensitiveNoteNotAcknowledged(PermissionError):
    pass


@dataclass(frozen=True)
class SavedNote:
    relative_path: str
    images: tuple[str, ...] = ()


def slug(text: str, words: int = 6) -> str:
    """ASCII, lowercase, hyphenated: safe for any file system."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    parts = re.findall(r"[a-z0-9]+", plain)[:words]
    return "-".join(parts)[:60].strip("-") or "demanda"


def note_findings(text: str) -> tuple[SensitiveFinding, ...]:
    return find_sensitive(text)


def planned_name(memory: MemoryService, title: str, when: datetime) -> str | None:
    """Where the note would go, for showing before saving (None when there is no Inbox)."""
    folder = memory.inbox_folder()
    if folder is None:
        return None
    return f"{folder}/{NOTE_PREFIX}-{when:%Y-%m-%d-%H%M}-{slug(title)}.md"


def referenced_images(text: str, count: int) -> list[int]:
    """Image numbers (1-based) whose reference is still in the text."""
    return sorted({int(n) for n in _MARKER.findall(text) if 1 <= int(n) <= count})


def _inbox(memory: MemoryService) -> tuple[Path, str]:
    folder = memory.inbox_folder()
    if memory.root is None or folder is None:
        raise NoteRefused("A memória não tem uma pasta Inbox. Nada foi gravado.")
    root = memory.root.resolve(strict=True)
    inbox = (memory.root / folder).resolve(strict=True)
    if not inbox.is_relative_to(root) or inbox.parent != root:
        raise NoteRefused("A pasta Inbox fica fora da memória. Nada foi gravado.")
    return inbox, folder


def _create(target: Path, data: bytes) -> None:
    # "x": create only; an existing file is never touched.
    with open(target, "xb") as stream:
        stream.write(data)


def save_note(memory: MemoryService, title: str, text: str, when: datetime,
              acknowledge_sensitive: bool = False, images: Sequence[bytes] = ()) -> SavedNote:
    if type(text) is not str or not text.strip():
        raise NoteRefused("A nota está vazia.")
    if len(text) > MAX_NOTE_CHARS:
        raise NoteRefused("A nota é grande demais.")
    if note_findings(text) and acknowledge_sensitive is not True:
        raise SensitiveNoteNotAcknowledged("A nota tem dados sensíveis; confirme antes de guardar.")
    wanted = referenced_images(text, len(images))
    if len(wanted) > MAX_NOTE_IMAGES:
        raise NoteRefused("A nota tem imagens demais.")
    for number in wanted:
        png = images[number - 1]
        if type(png) is not bytes or not png.startswith(_PNG_SIGNATURE) or len(png) > MAX_IMAGE_BYTES:
            raise NoteRefused("Uma das imagens não é um PNG válido. Nada foi gravado.")
    inbox, folder = _inbox(memory)
    base = f"{NOTE_PREFIX}-{when:%Y-%m-%d-%H%M}-{slug(title)}"
    for attempt in range(1, 100):
        stem = base + (f"-{attempt}" if attempt > 1 else "")
        names = {number: f"{stem}-imagem-{number}.png" for number in wanted}
        written: list[Path] = []
        try:
            for number, name in names.items():
                _create(inbox / name, images[number - 1])
                written.append(inbox / name)
            body = _MARKER.sub(lambda m: f"({names[int(m.group(1))]})" if int(m.group(1)) in names
                               else m.group(0), text)
            _create(inbox / f"{stem}.md", (body.rstrip() + "\n").encode("utf-8"))
        except FileExistsError:
            _undo(written)  # only files created in this attempt
            continue
        except OSError as error:
            _undo(written)
            raise NoteRefused(f"Não foi possível gravar a nota ({error.__class__.__name__}).") from None
        return SavedNote(Path(folder, f"{stem}.md").as_posix(),
                         tuple(Path(folder, names[n]).as_posix() for n in wanted))
    raise NoteRefused("Já existem notas demais com este nome. Nada foi gravado.")


def _undo(paths: list[Path]) -> None:
    for path in paths:
        try:
            path.unlink()
        except OSError:
            pass
