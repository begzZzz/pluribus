"""Terminal blocks of the "Integrar IAs" canvas (0.8d).

Each terminal block runs a plain PowerShell in a Windows pseudo-console (ConPTY,
through pywinpty) and shows it with xterm.js. Rules kept here:

- Pluribus never types into a terminal: only the user's keys (from the page) reach it.
- Pluribus never starts a command-line IA by itself; it only says which ones it found.
- Output stays in memory while the app is open; nothing of a terminal is saved to disk.
- A terminal restored from a saved canvas does not start until the user asks.

The pseudo-console is reached through a `spawn` function so tests can use a fake one.
"""

from __future__ import annotations

import os
import shutil
import threading
import time
from enum import Enum
from pathlib import Path
from typing import Callable

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

SHELL_COMMAND = "powershell.exe -NoLogo"
EXTRA_ENVIRONMENT: dict[str, str] = {}      # 1.0: how the IAs of the terminals reach the app (team_talk)
MAX_RUNNING = 6                 # each one is a PowerShell (~65 MB) plus its share of the web view
HISTORY_LIMIT = 256 * 1024      # characters kept to redraw a terminal page that reloads
QUIET_AFTER_S = 1.5             # no output for this long: the terminal is waiting for the user
DEFAULT_SIZE = (100, 28)        # columns, rows until the page reports its real size
TERMINAL_PAGE = Path(__file__).resolve().parent / "web" / "terminal" / "terminal.html"


class TerminalState(str, Enum):
    NOT_STARTED = "nao_iniciado"
    RUNNING = "rodando"
    WAITING = "esperando"
    EXITED = "encerrado"
    FAILED = "falhou"


STATE_LABELS = {
    TerminalState.NOT_STARTED: "Não iniciado",
    TerminalState.RUNNING: "Trabalhando",
    TerminalState.WAITING: "Esperando você",
    TerminalState.EXITED: "Encerrado",
    TerminalState.FAILED: "Não abriu",
}

# Command-line IAs Pluribus looks for. It never runs them: the user types the name.
KNOWN_CLIS = (
    ("claude", ""),
    ("codex", ""),
    ("agy", "O agy, no plano pessoal, pode usar suas conversas para treinar modelos; "
            "dá para desligar nas configurações dele."),
    ("muse", ""),
)

# Where the official installers put them, for when the installer did not add the folder to PATH.
KNOWN_FOLDERS = (
    r"%USERPROFILE%\.local\bin",                          # claude
    r"%LOCALAPPDATA%\Programs\OpenAI\Codex\bin",          # codex
    r"%LOCALAPPDATA%\agy\bin",                             # agy
    r"%LOCALAPPDATA%\Programs\muse",                       # muse
    r"%APPDATA%\npm",                                      # any of them installed with npm
)


def _registry_path() -> list[str]:
    """PATH as Windows has it now. A program keeps the PATH of the moment it was opened, so an IA
    installed after Pluribus opened would be missed without this. Only reads."""
    try:
        import winreg
    except ImportError:
        return []
    folders: list[str] = []
    for root, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, "Environment")):
        try:
            with winreg.OpenKey(root, key) as handle:
                folders += str(winreg.QueryValueEx(handle, "Path")[0]).split(os.pathsep)
        except OSError:
            continue
    return folders


def terminal_path(current: str | None = None, registry: Callable[[], list[str]] = _registry_path) -> str:
    """The PATH of the terminals: Pluribus's own, then what Windows has now, then the installers'
    folders that exist. Changes only the terminals, never the PATH of the PC."""
    folders = (os.environ.get("PATH", "") if current is None else current).split(os.pathsep)
    folders += [os.path.expandvars(folder) for folder in registry()]
    folders += [folder for folder in map(os.path.expandvars, KNOWN_FOLDERS) if os.path.isdir(folder)]
    seen: set[str] = set()
    kept = []
    for folder in folders:
        name = os.path.normcase(folder.strip().rstrip("\\/"))
        if name and name not in seen:
            seen.add(name)
            kept.append(folder.strip())
    return os.pathsep.join(kept)


def find_cli(name: str) -> str | None:
    return shutil.which(name, path=terminal_path())


def detect_clis(which: Callable[[str], str | None] = find_cli) -> list[dict]:
    """The known command-line IAs installed on this PC, as {name, note}. Only looks; runs nothing."""
    found = []
    for name, note in KNOWN_CLIS:
        try:
            present = which(name) is not None
        except OSError:
            present = False
        if present:
            found.append({"name": name, "note": note})
    return found


def default_spawn(command: str, cwd: str, columns: int, rows: int):
    """Start `command` in a new pseudo-console. Returns an object with read/write/setwinsize/
    isalive/terminate/exitstatus (pywinpty's PtyProcess)."""
    from winpty import PtyProcess
    _allow_ctrl_c_in_children()
    environment = {**os.environ, **EXTRA_ENVIRONMENT, "PATH": terminal_path()}
    environment.pop("NoDefaultCurrentDirectoryInExePath", None)      # a caution of Pluribus; the terminal is the user's
    return PtyProcess.spawn(command, cwd=cwd, dimensions=(rows, columns), env=environment)


def _allow_ctrl_c_in_children() -> None:
    """Windows passes "ignore Ctrl+C" from a process to the ones it starts. If whatever started
    Pluribus set it, Ctrl+C would not stop anything in the terminals (seen in 0.8d). Clearing it
    restores the normal behaviour; Pluribus itself has no console, so nothing else changes."""
    try:
        import ctypes
        ctypes.windll.kernel32.SetConsoleCtrlHandler(None, False)
    except (AttributeError, OSError):
        pass


class TerminalSession(QObject):
    """One terminal: its process, the text it printed and whether it waits for the user.
    The page connects to `output` and calls `attach`, `write`, `resize` and `start`."""

    output = Signal(str, int)        # text, sequence number (the page drops what it already has)
    stateChanged = Signal()
    _chunk = Signal(str, int)        # reader thread -> GUI thread (text, generation)
    _ended = Signal(int)

    def __init__(self, block_id: str, folder: str | None, spawn, clock, can_start: Callable[[], str],
                 parent=None, home: Callable[[], str] = lambda: str(Path.home())) -> None:
        super().__init__(parent)
        self.block_id = block_id
        self._folder = folder
        self._spawn = spawn
        self._clock = clock
        self._can_start = can_start
        self._home = home
        self._process = None
        self._state = TerminalState.NOT_STARTED
        self._problem = ""
        self._history: list[str] = []
        self._history_size = 0
        self._sequence = 0
        self._last_output = 0.0
        self._size = DEFAULT_SIZE
        self._generation = 0             # one per start, so a late message of an old process is dropped
        self.auto_start = False
        self._chunk.connect(self._on_chunk)
        self._ended.connect(self._on_ended)

    # ----- properties read by QML -----------------------------------------------------------
    def _get_state(self) -> str:
        return self._state.value

    def _get_state_label(self) -> str:
        return STATE_LABELS[self._state]

    def _get_problem(self) -> str:
        return self._problem

    def _get_running(self) -> bool:
        return self._state in (TerminalState.RUNNING, TerminalState.WAITING)

    state = Property(str, _get_state, notify=stateChanged)
    stateLabel = Property(str, _get_state_label, notify=stateChanged)
    problem = Property(str, _get_problem, notify=stateChanged)
    running = Property(bool, _get_running, notify=stateChanged)

    @property
    def started(self) -> bool:
        return self._generation > 0

    @property
    def size(self) -> tuple[int, int]:
        return self._size

    def history_text(self) -> str:
        return "".join(self._history)

    # ----- internals -------------------------------------------------------------------------
    def _set_state(self, state: TerminalState, problem: str = "") -> None:
        if state is not self._state or problem != self._problem:
            self._state = state
            self._problem = problem
            self.stateChanged.emit()

    def _remember(self, text: str) -> None:
        self._history.append(text)
        self._history_size += len(text)
        while self._history_size > HISTORY_LIMIT and len(self._history) > 1:
            self._history_size -= len(self._history.pop(0))
        self._sequence += 1
        self.output.emit(text, self._sequence)

    def _on_chunk(self, text: str, generation: int) -> None:
        if generation != self._generation:
            return
        self._last_output = self._clock()
        self._remember(text)
        if self._state is TerminalState.WAITING:
            self._set_state(TerminalState.RUNNING)

    def _on_ended(self, generation: int) -> None:
        if generation != self._generation or self._state not in (TerminalState.RUNNING, TerminalState.WAITING):
            return
        code = getattr(self._process, "exitstatus", None)
        self._process = None
        self._remember("\r\n\x1b[2m[Terminal encerrado" + (f", código {code}" if code is not None else "") + "]\x1b[0m\r\n")
        self._set_state(TerminalState.EXITED)

    def _read_loop(self, process, generation: int) -> None:
        try:
            while True:
                try:
                    data = process.read(4096)
                except (EOFError, OSError):
                    break
                if data:
                    self._chunk.emit(data, generation)
                elif not process.isalive():
                    break
            self._ended.emit(generation)
        except RuntimeError:
            pass  # the block was removed while the process was ending; nobody left to tell

    def check_quiet(self) -> None:
        """Called on a timer: a running terminal with no output for a while waits for the user."""
        if self._state is TerminalState.RUNNING and self._clock() - self._last_output >= QUIET_AFTER_S:
            self._set_state(TerminalState.WAITING)

    # ----- slots called by the page / QML ----------------------------------------------------
    @Slot(result="QVariantMap")
    def attach(self) -> dict:
        """What the page must draw first: the kept text and its sequence number."""
        return {"text": self.history_text(), "sequence": self._sequence}

    @Slot()
    def ready(self) -> None:
        """The page is drawn. A terminal the user just added starts now."""
        if self.auto_start and self._state is TerminalState.NOT_STARTED:
            self.auto_start = False
            self.start()

    @Slot()
    def start(self) -> None:
        if self._state in (TerminalState.RUNNING, TerminalState.WAITING):
            return
        refusal = self._can_start()
        if refusal:
            self._set_state(TerminalState.FAILED, refusal)
            return
        folder = self._folder if self._folder and os.path.isdir(self._folder) else self._home()
        columns, rows = self._size
        try:
            process = self._spawn(SHELL_COMMAND, folder, columns, rows)
        except Exception as error:  # noqa: BLE001 - any failure to start is shown, never raised into Qt
            self._set_state(TerminalState.FAILED, f"Não foi possível abrir o PowerShell ({type(error).__name__}).")
            return
        self._generation += 1
        self._process = process
        self._last_output = self._clock()
        self._set_state(TerminalState.RUNNING)
        threading.Thread(target=self._read_loop, args=(process, self._generation), daemon=True,
                         name=f"pluribus-terminal-{self.block_id}").start()

    @Slot(str)
    def write(self, data: str) -> None:
        """Keys and pastes the user made in this terminal's page. Nothing else calls this."""
        process = self._process
        if process is None or not data:
            return
        try:
            process.write(data)
        except (EOFError, OSError):
            pass  # the process is ending; the reader thread reports it

    @Slot(int, int)
    def resize(self, columns: int, rows: int) -> None:
        if columns < 2 or rows < 1 or columns > 1000 or rows > 500:
            return
        self._size = (int(columns), int(rows))
        process = self._process
        if process is not None:
            try:
                process.setwinsize(int(rows), int(columns))
            except (EOFError, OSError):
                pass

    def stop(self) -> None:
        """End the process (block removed or app closing)."""
        process, self._process = self._process, None
        self._generation += 1
        if process is not None:
            try:
                process.terminate(force=True)
            except Exception:  # noqa: BLE001 - already gone
                pass
        if self._state in (TerminalState.RUNNING, TerminalState.WAITING):
            self._set_state(TerminalState.EXITED)


class TerminalManager(QObject):
    """All terminal sessions of the canvas, by block id."""

    runningChanged = Signal()
    clisChanged = Signal()

    def __init__(self, spawn=default_spawn, clock=time.monotonic, which=find_cli, parent=None) -> None:
        super().__init__(parent)
        self._spawn = spawn
        self._clock = clock
        self._sessions: dict[str, TerminalSession] = {}
        self._which = which
        self.clis = detect_clis(which)
        self.home = str(Path.home())        # where a terminal without a folder of its own opens
        self._timer = QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._tick)

    def session(self, block_id: str, folder: str | None = None) -> TerminalSession:
        existing = self._sessions.get(block_id)
        if existing is not None:
            return existing
        created = TerminalSession(block_id, folder, self._spawn, self._clock, self._refusal, self,
                                  lambda: self.home)
        created.stateChanged.connect(self._on_state)
        self._sessions[block_id] = created
        return created

    def refresh_clis(self) -> None:
        """Look again: the user may have installed an IA in one of these terminals."""
        found = detect_clis(self._which)
        if found != self.clis:
            self.clis = found
            self.clisChanged.emit()

    def has(self, block_id: str) -> bool:
        return block_id in self._sessions

    def is_running(self, block_id: str) -> bool:
        session = self._sessions.get(block_id)
        return session is not None and session.running

    def was_started(self, block_id: str) -> bool:
        """Its page exists on the screen and must be kept."""
        session = self._sessions.get(block_id)
        return session is not None and session.started

    def _refusal(self) -> str:
        if self.running_count >= MAX_RUNNING:
            return f"Já há {MAX_RUNNING} terminais abertos. Feche um para abrir outro."
        return ""

    def _on_state(self) -> None:
        if self.running_count:
            self._timer.start()
        else:
            self._timer.stop()
        self.runningChanged.emit()

    def _tick(self) -> None:
        for session in list(self._sessions.values()):
            session.check_quiet()

    @property
    def running_count(self) -> int:
        return sum(1 for session in self._sessions.values() if session.running)

    def remove(self, block_id: str) -> None:
        session = self._sessions.pop(block_id, None)
        if session is not None:
            session.stop()
            session.deleteLater()
            self._on_state()

    def stop_all(self) -> None:
        for session in self._sessions.values():
            session.stop()
