"""Files: the programs of Windows by their full address, and writing a file so that it is always either the old one or the new one, whole (1.0)."""

from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

WAITS = (0.02, 0.05, 0.1, 0.2, 0.4)


def windows_program(name: str) -> str:
    """A program of Windows itself, by its full address: only by name, Windows would first try a file of that name in the current folder."""
    system = Path(os.environ.get("SystemRoot") or r"C:\Windows") / "System32"
    return str((system / "WindowsPowerShell" / "v1.0" if name == "powershell.exe" else system) / name) if os.name == "nt" else name


def swap(source: Path | str, target: Path) -> None:
    """os.replace, insisting for a moment: on Windows an antivirus or OneDrive may be holding the file."""
    for wait in WAITS:
        try:
            os.replace(source, target)
            return
        except PermissionError:
            time.sleep(wait)
    os.replace(source, target)


def write_atomic(target: Path, data: bytes, prefix: str = ".pluribus-") -> None:
    handle, temporary = tempfile.mkstemp(prefix=prefix, suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())       # on the disk before the swap: a power cut never leaves half a file
        swap(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
