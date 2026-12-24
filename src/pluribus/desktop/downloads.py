"""The image the user has just downloaded (1.0). Some apps say "copied" and put nothing on the clipboard;
a download always works. The folder is looked at only while a request waits for an image, only for new
image files, and nothing in it is changed."""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from pluribus.desktop.copied_image import FILE_TYPES

EVERY_MS = 1_200
# Names the IAs give to what they generate: these are taken at once, the others after a click.
_FROM_AN_IA = re.compile(r"gemini|chatgpt|dall[-_ .]?e|nano[-_ ]?banana|imagen|meta[-_ ]?ai", re.I)


def made_by_an_ia(path: Path) -> bool:
    return _FROM_AN_IA.search(path.stem) is not None


def pictures(folder: Path | None) -> dict[Path, tuple[float, int]]:
    """path -> (when, size), only the images of the folder itself."""
    found = {}
    try:
        for path in folder.iterdir() if folder is not None else ():
            if path.suffix.lower() in FILE_TYPES and path.is_file():
                seen = path.stat()
                found[path] = (max(seen.st_mtime, seen.st_ctime), seen.st_size)
    except OSError:
        pass
    return found


def latest(folder: Path | None, minutes: int = 30) -> Path | None:
    """The newest image, if it arrived a little while ago."""
    found = pictures(folder)
    newest = max(found, key=lambda path: found[path][0], default=None)
    return newest if newest is not None and found[newest][0] >= time.time() - minutes * 60 else None


class DownloadWatch(QObject):
    arrived = Signal(str)

    def __init__(self, folder: Callable[[], Path | None], parent=None) -> None:
        super().__init__(parent)
        self._folder, self._known, self._growing = folder, {}, {}
        self._timer = QTimer(self)
        self._timer.setInterval(EVERY_MS)
        self._timer.timeout.connect(self.look)

    @property
    def armed(self) -> bool:
        return self._timer.isActive()

    def arm(self) -> None:
        if not self.armed:
            self._known, self._growing = pictures(self._folder()), {}
            self._timer.start()

    def cancel(self) -> None:
        self._timer.stop()

    def look(self) -> None:
        for path, seen in pictures(self._folder()).items():
            if self._known.get(path) == seen or not seen[1]:
                continue
            if self._growing.get(path) != seen:       # still being written: look again
                self._growing[path] = seen
                continue
            self._known[path] = seen
            self.arrived.emit(str(path))
            return
