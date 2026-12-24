"""The first opening (1.0): the brain, and then the IAs, each one signed in by its own official program.

Creating the brain needs no account. The IAs do: a terminal of Windows opens with the program of the company,
the user signs in there, and Pluribus asks one tiny question to know that it worked. Pluribus never sees a
password. Claude is the exception: Anthropic asks for an API key in applications of other developers.
"""

from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path
from typing import Callable

from PySide6.QtCore import Property, QObject, QStandardPaths, QTimer, Signal, Slot

from pluribus.desktop.connections import INSTALL
from pluribus.desktop.terminals import terminal_path
from pluribus.files import windows_program
from pluribus.memory.service import ENTRY_FILE, PRIMARY_CONTEXT

log = logging.getLogger(__name__)
QUESTION = "Responda apenas com a palavra: pronto"
_LOGIN = {"chatgpt": "codex login", "gemini": "agy"}
_AFTER = {"chatgpt": "Entre com a sua conta do ChatGPT na página que abrir.",
          "gemini": "Entre com a sua conta Google. Depois de entrar, feche esta janela."}
_NEW_PATH = ("$env:Path = [Environment]::GetEnvironmentVariable('Path','User') + ';' + "
             "[Environment]::GetEnvironmentVariable('Path','Machine') + ';' + $env:Path")


def documents_folder() -> Path:
    return Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation) or Path.home())


def is_brain(folder: Path) -> bool:
    return (folder / ENTRY_FILE).is_file() and (folder / PRIMARY_CONTEXT).is_file()


def find_brain(parent: Path) -> Path | None:
    """A brain already made, right inside this folder. Looks only for the names of two files; opens nothing."""
    try:
        return next((folder for folder in sorted(parent.iterdir()) if folder.is_dir() and is_brain(folder)), None)
    except OSError:
        return None


def script(platform_id: str, installed: bool) -> str:
    """What the terminal runs: the official installer, if needed, and the sign-in of the program."""
    program, command, _ = INSTALL[platform_id]
    parts = [] if installed else [f"Write-Host 'Instalando o {program}, do site oficial...'", command, _NEW_PATH]
    if platform_id in _LOGIN:
        parts += [f"Write-Host '{_AFTER[platform_id]}'", _LOGIN[platform_id]]
    return "; ".join(parts + ["Read-Host 'Terminou? Aperte Enter para voltar ao Pluribus'"])


def open_terminal(text: str):
    """A window of PowerShell, seen by the user. The policy is only of this window."""
    return subprocess.Popen(
        [windows_program("powershell.exe"), "-NoLogo", "-NoProfile", "-ExecutionPolicy", "RemoteSigned", "-Command", text],
        env={**os.environ, "PATH": terminal_path()}, cwd=str(Path.home()),
        creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))


class FirstSteps(QObject):
    changed = Signal()

    def __init__(self, ai, names: Callable[[], dict[str, str]], ask_key: Callable[[str], None], has_key: Callable[[str], bool],
                 terminal: Callable[[str], object] = open_terminal, parent=None) -> None:
        super().__init__(parent)
        self._ai, self._names, self._ask_key, self._has_key, self._terminal = ai, names, ask_key, has_key, terminal
        self._open, self._error = False, ""
        self._windows: dict[str, object] = {}
        self._asking: dict[str, object] = {}
        self._watch = QTimer(self)
        self._watch.setInterval(700)
        self._watch.timeout.connect(self._look)
        ai.changed.connect(self.changed)

    def _row(self, platform_id: str) -> dict:
        program = INSTALL[platform_id][0]
        state = "asking" if platform_id in self._asking else "window" if platform_id in self._windows else self._ai.state(platform_id)[0]
        by_key = platform_id not in _LOGIN
        text, action = {
            "missing": (f"Falta o programa oficial, {program}.", "Instalar" if by_key else "Instalar e entrar"),
            "asking": ("Conferindo…", ""), "checking": ("Conferindo…", ""),
            "window": ("Termine na janela que abriu. Quando ela fechar, eu confiro.", ""),
            "verified": ("Pronta: já respondeu.", ""),
            "failed": ("Não respondeu. Entre de novo ou confira o plano.", "Usar chave de API" if by_key else "Entrar"),
        }.get(state, ("Instalada. Falta entrar ou conferir.", "Usar chave de API" if by_key else "Entrar"))
        if by_key and action == "Usar chave de API" and self._has_key(platform_id):
            text, action = "Chave guardada. Clique em Conferir.", ""
        return {"id": platform_id, "name": self._names().get(platform_id, platform_id), "state": state, "text": text, "action": action}

    def _get_state(self) -> dict:
        rows = [self._row(pid) for pid in INSTALL] if self._open else []
        return {"open": self._open, "error": self._error, "ias": rows, "ready": sum(row["state"] == "verified" for row in rows),
                "canCheck": any(row["state"] in ("installed", "failed") for row in rows)}

    state = Property("QVariantMap", _get_state, notify=changed)

    @Slot()
    def show(self) -> None:
        self._open, self._error = True, ""
        self._ai.refresh()
        self.changed.emit()

    @Slot()
    def hide(self) -> None:
        self._open = False
        self.changed.emit()

    @Slot(str)
    def connect_ia(self, platform_id: str) -> None:
        if platform_id not in INSTALL or platform_id in self._windows or platform_id in self._asking:
            return
        installed = self._ai.available(platform_id)
        if installed and platform_id not in _LOGIN:
            self._ask_key(platform_id)
            if self._has_key(platform_id):
                self._check(platform_id)
            self.changed.emit()
            return
        try:
            self._windows[platform_id] = self._terminal(script(platform_id, installed))
            self._error = ""
            self._watch.start()
        except OSError:
            log.exception("Janela do PowerShell não abriu")
            self._error = "Não foi possível abrir o PowerShell. O manual, em Configurações, mostra como fazer à mão."
        self.changed.emit()

    def _look(self) -> None:
        for platform_id, window in list(self._windows.items()):
            if window.poll() is not None:
                del self._windows[platform_id]
                self._ai.refresh()
                if platform_id in _LOGIN:       # Claude still needs the key
                    self._check(platform_id)
        if not self._windows:
            self._watch.stop()
        self.changed.emit()

    @Slot()
    def checkAll(self) -> None:
        self._ai.refresh()
        for platform_id in INSTALL:
            if platform_id not in self._windows and self._ai.state(platform_id)[0] != "verified":
                self._check(platform_id)
        self.changed.emit()

    def _check(self, platform_id: str) -> None:
        if platform_id in self._asking:
            return
        request = self._ai.ask(platform_id, QUESTION)
        if request is None:
            return
        self._asking[platform_id] = request

        def done(_answer: str, _problem: str) -> None:
            if self._asking.get(platform_id) is request:
                del self._asking[platform_id]
                self.changed.emit()
        request.done.connect(done)

    def close(self) -> None:
        self._watch.stop()              # the windows are of the user: they stay
        for request in self._asking.values():
            request.cancel()
        self._asking = {}
