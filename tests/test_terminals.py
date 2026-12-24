"""0.8d: terminal blocks. A fake pseudo-console stands in for PowerShell, so these tests
start no real process; the real one is checked in a real window (validacao-0.8d)."""
import os
import queue
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pluribus.advanced.workspace import BlockKind, InMemoryWorkspaceStore  # noqa: E402
from pluribus.desktop import terminals as term  # noqa: E402
from pluribus.desktop.canvas import CanvasBridge, create_canvas_widget  # noqa: E402
from pluribus.desktop.terminals import (  # noqa: E402
    MAX_RUNNING, SHELL_COMMAND, TerminalManager, TerminalState, detect_clis,
)


def _app():
    return QApplication.instance() or QApplication([])


class FakeProcess:
    def __init__(self):
        self.incoming = queue.Queue()
        self.written = []
        self.sizes = []
        self.alive = True
        self.exitstatus = None
        self.terminated = False

    def read(self, _size):
        try:
            item = self.incoming.get(timeout=5)
        except queue.Empty:
            raise EOFError from None  # a test that forgot to stop it: end quietly
        if item is None:
            self.alive = False
            raise EOFError
        return item

    def write(self, data):
        self.written.append(data)

    def setwinsize(self, rows, columns):
        self.sizes.append((rows, columns))

    def isalive(self):
        return self.alive

    def terminate(self, force=False):
        self.terminated = True
        self.alive = False
        self.incoming.put(None)

    def say(self, text):
        self.incoming.put(text)

    def end(self, code=0):
        self.exitstatus = code
        self.incoming.put(None)


class FakeSpawn:
    def __init__(self, fail=False):
        self.calls = []
        self.processes = []
        self.fail = fail

    def __call__(self, command, cwd, columns, rows):
        if self.fail:
            raise FileNotFoundError("powershell")
        self.calls.append((command, cwd, columns, rows))
        process = FakeProcess()
        self.processes.append(process)
        return process


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def _wait(condition, timeout=3.0):
    app = _app()
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


def _manager(spawn=None, clock=None, which=lambda name: None):
    _app()
    return TerminalManager(spawn=spawn or FakeSpawn(), clock=clock or Clock(), which=which)


def test_detect_clis_only_looks_in_path_and_warns_about_agy():
    found = detect_clis(lambda name: f"C:\\bin\\{name}.exe" if name in ("claude", "agy") else None)
    assert [cli["name"] for cli in found] == ["claude", "agy"]
    assert found[0]["note"] == ""
    assert "treinar" in found[1]["note"] and "desligar" in found[1]["note"]
    assert detect_clis(lambda name: None) == []

    def broken(name):
        raise OSError("PATH ilegível")
    assert detect_clis(broken) == []


def test_start_opens_plain_powershell_in_the_folder_or_home(tmp_path):
    spawn = FakeSpawn()
    manager = _manager(spawn)
    in_folder = manager.session("b1", str(tmp_path))
    in_folder.start()
    missing = manager.session("b2", str(tmp_path / "nao-existe"))
    missing.start()
    assert spawn.calls[0] == (SHELL_COMMAND, str(tmp_path), 100, 28)
    assert spawn.calls[1][1] == os.path.expanduser("~")
    assert SHELL_COMMAND == "powershell.exe -NoLogo"  # no CLI is ever started by Pluribus
    assert in_folder.state == "rodando" and in_folder.running
    in_folder.start()  # a second start of a running terminal does nothing
    assert len(spawn.calls) == 2
    manager.stop_all()


def test_output_is_kept_numbered_and_the_quiet_terminal_waits_for_the_user():
    spawn, clock = FakeSpawn(), Clock()
    manager = _manager(spawn, clock)
    session = manager.session("b1")
    received = []
    session.output.connect(lambda text, seq: received.append((text, seq)))
    session.start()
    spawn.processes[0].say("PS C:\\> ")
    assert _wait(lambda: received)
    assert received == [("PS C:\\> ", 1)]
    assert session.attach() == {"text": "PS C:\\> ", "sequence": 1}

    clock.now += 1.0
    session.check_quiet()
    assert session.state == "rodando"
    clock.now += 0.6
    session.check_quiet()
    assert session.state == "esperando" and session.stateLabel == "Esperando você"
    spawn.processes[0].say("trabalhando...")
    assert _wait(lambda: session.state == "rodando")
    manager.stop_all()


def test_only_the_users_keys_reach_the_process_and_sizes_are_checked():
    spawn = FakeSpawn()
    manager = _manager(spawn)
    session = manager.session("b1")
    session.write("ignorado antes de abrir")
    session.resize(120, 40)   # remembered for the start
    session.start()
    assert spawn.calls[0][2:] == (120, 40)
    process = spawn.processes[0]
    session.write("claude\r")
    session.write("")
    session.resize(90, 20)
    session.resize(1, 20)      # nonsense sizes are ignored
    session.resize(5000, 20)
    assert process.written == ["claude\r"]
    assert process.sizes == [(20, 90)]
    manager.stop_all()


def test_exit_is_shown_and_a_late_message_of_an_old_process_is_dropped():
    spawn = FakeSpawn()
    manager = _manager(spawn)
    session = manager.session("b1")
    session.start()
    first = spawn.processes[0]
    first.end(code=3)
    assert _wait(lambda: session.state == "encerrado")
    assert "[Terminal encerrado, código 3]" in session.attach()["text"]
    assert not session.running

    session.start()  # "Abrir de novo"
    assert session.state == "rodando" and len(spawn.processes) == 2
    session._chunk.emit("velho", 1)   # from the first process: ignored
    session._ended.emit(1)
    _app().processEvents()
    assert "velho" not in session.attach()["text"] and session.state == "rodando"
    manager.stop_all()


def test_failure_to_start_is_explained_never_raised():
    manager = _manager(FakeSpawn(fail=True))
    session = manager.session("b1")
    session.start()
    assert session.state == "falhou" and session.stateLabel == "Não abriu"
    assert "PowerShell" in session.problem


def test_running_terminals_are_limited():
    spawn = FakeSpawn()
    manager = _manager(spawn)
    for index in range(MAX_RUNNING):
        manager.session(f"b{index}").start()
    extra = manager.session("extra")
    extra.start()
    assert manager.running_count == MAX_RUNNING
    assert extra.state == "falhou" and "Feche um" in extra.problem
    manager.remove("b0")
    extra.start()
    assert extra.state == "rodando"
    manager.stop_all()


def test_history_is_capped(monkeypatch):
    monkeypatch.setattr(term, "HISTORY_LIMIT", 10)
    spawn = FakeSpawn()
    manager = _manager(spawn)
    session = manager.session("b1")
    session.start()
    for chunk in ("aaaa", "bbbb", "cccc", "dddd"):
        spawn.processes[0].say(chunk)
    assert _wait(lambda: session.attach()["sequence"] == 4)
    assert session.attach()["text"] == "ccccdddd"
    manager.stop_all()


def test_remove_and_stop_all_end_the_processes():
    spawn = FakeSpawn()
    manager = _manager(spawn)
    manager.session("b1").start()
    manager.session("b2").start()
    manager.remove("b1")
    assert spawn.processes[0].terminated and not manager.has("b1")
    assert manager.running_count == 1
    manager.stop_all()
    assert spawn.processes[1].terminated and manager.running_count == 0


# ----- the canvas bridge and screen ------------------------------------------------------------

def _bridge(available=True, spawn=None, which=lambda name: None):
    manager = _manager(spawn or FakeSpawn(), which=which)
    return CanvasBridge(InMemoryWorkspaceStore(), lambda: None, terminals=manager,
                        terminals_available=available)


def test_bridge_adds_a_started_terminal_and_removing_it_ends_it():
    spawn = FakeSpawn()
    bridge = _bridge(spawn=spawn)
    block_id = bridge.addTerminal(10, 20)
    assert bridge.workspace.block(block_id).kind is BlockKind.TERMINAL
    session = bridge.terminal(block_id)
    assert session.running and len(spawn.calls) == 1
    assert bridge.terminalFolder(block_id) == os.path.expanduser("~")
    bridge.removeBlock(block_id)
    assert spawn.processes[0].terminated and bridge.terminals.running_count == 0
    assert bridge.terminal(block_id) is None


def test_bridge_without_the_web_engine_adds_no_terminal():
    bridge = _bridge(available=False)
    assert bridge.addTerminal(0, 0) == "" and bridge.workspace.blocks == ()
    note = bridge.addNote(0, 0)
    assert bridge.terminal(note) is None and bridge.terminalFolder(note) == ""


def test_restored_terminal_waits_for_a_click():
    spawn = FakeSpawn()
    manager = _manager(spawn)
    store = InMemoryWorkspaceStore()
    first = CanvasBridge(store, lambda: None, terminals=_manager(FakeSpawn()), terminals_available=True)
    block_id = first.addTerminal(0, 0)
    first.terminals.stop_all()
    reopened = CanvasBridge(store, lambda: None, terminals=manager, terminals_available=True)
    session = reopened.terminal(block_id)
    assert session.state == "nao_iniciado" and spawn.calls == []
    session.ready()   # the page loading does not start it either
    assert spawn.calls == []


def test_hint_names_what_was_found_and_never_more():
    none = _bridge()
    assert "Nenhuma IA de linha de comando" in none.terminalHint
    some = _bridge(which=lambda name: "x" if name in ("codex", "agy") else None)
    assert "Encontradas neste PC: codex, agy." in some.terminalHint
    assert "treinar" in some.terminalHint and "claude" not in some.terminalHint


def _find(item, name):
    if item.objectName() == name:
        return item
    for child in item.childItems():
        found = _find(child, name)
        if found is not None:
            return found
    return None


def _screen(bridge):
    from PySide6.QtCore import QtMsgType, qInstallMessageHandler
    messages = []
    previous = qInstallMessageHandler(
        lambda kind, context, text: messages.append(text)
        if kind != QtMsgType.QtDebugMsg and not text.startswith("QFontDatabase") else None)
    try:
        widget, errors = create_canvas_widget(bridge)
        widget.resize(1300, 800)
        for _ in range(5):
            _app().processEvents()
    finally:
        qInstallMessageHandler(previous)
    assert errors == ()
    return widget, messages


def _restored_terminal(available):
    store = InMemoryWorkspaceStore()
    first = CanvasBridge(store, lambda: None, terminals=_manager(), terminals_available=True)
    first.addTerminal(0, 0)
    first.terminals.stop_all()
    spawn = FakeSpawn()
    return CanvasBridge(store, lambda: None, terminals=_manager(spawn), terminals_available=available), spawn


def test_screen_without_web_engine_explains_and_offers_no_terminal():
    bridge, spawn = _restored_terminal(available=False)
    widget, messages = _screen(bridge)
    root = widget.rootObject()
    assert messages == []
    assert not _find(root, "addTerminalButton").property("enabled")
    assert "componente web" in _find(root, "terminalMessage").property("text")
    assert not _find(root, "startTerminalButton").property("visible")
    assert _find(root, "terminalWeb") is None and spawn.calls == []
    widget.deleteLater()


def test_screen_shows_a_restored_terminal_closed_with_its_folder_and_state():
    bridge, spawn = _restored_terminal(available=True)
    widget, messages = _screen(bridge)
    root = widget.rootObject()
    assert messages == []
    assert _find(root, "addTerminalButton").property("enabled")
    assert _find(root, "terminalState").property("text") == "Não iniciado"
    assert "Terminal fechado" in _find(root, "terminalMessage").property("text")
    start = _find(root, "startTerminalButton")
    assert start.property("visible") and start.property("label") == "Abrir terminal"
    assert "Nenhuma IA" in _find(root, "terminalHint").property("text")
    assert _find(root, "terminalWeb") is None and spawn.calls == []  # no page, no process until asked
    widget.deleteLater()


def test_closing_the_window_asks_when_terminals_run():
    from PySide6.QtGui import QCloseEvent
    from pluribus.desktop.app import MainWindow
    _app()
    spawn = FakeSpawn()
    # Web engine off (headless test): the sessions are started directly, without their pages.
    window = MainWindow(terminals=_manager(spawn), terminals_available=False)
    asked = []
    window.confirm_close_terminals = lambda count, talking=0, working=False: asked.append(count) or False
    window.canvas_bridge.terminals.session("b1").start()
    window.canvas_bridge.terminals.session("b2").start()

    refused = QCloseEvent()
    window.closeEvent(refused)
    assert asked == [2] and not refused.isAccepted()
    assert window.canvas_bridge.terminals.running_count == 2

    window.confirm_close_terminals = lambda count, talking=0, working=False: asked.append(count) or True
    accepted = QCloseEvent()
    window.closeEvent(accepted)
    assert asked == [2, 2] and accepted.isAccepted()
    assert all(process.terminated for process in spawn.processes)
    window.deleteLater()


def test_closing_without_running_terminals_asks_nothing():
    from PySide6.QtGui import QCloseEvent
    from pluribus.desktop.app import MainWindow
    _app()
    window = MainWindow(terminals=_manager(), terminals_available=False)
    window.confirm_close_terminals = lambda count, talking=0, working=False: pytest.fail("não devia perguntar")
    event = QCloseEvent()
    window.closeEvent(event)
    assert event.isAccepted()
    window.deleteLater()


# ----- finding the IAs, and several workspaces --------------------------------------------------

def test_terminal_path_adds_what_windows_has_now_and_the_installers_folders(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "user"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    agy = tmp_path / "agy" / "bin"
    agy.mkdir(parents=True)
    path = term.terminal_path("C:\\Um;C:\\Dois\\", lambda: ["c:\\dois", "%LOCALAPPDATA%\\novo", ""]).split(os.pathsep)
    assert path == ["C:\\Um", "C:\\Dois\\", str(tmp_path / "novo"), str(agy)]  # own order first, no repeats


def test_an_ia_installed_later_is_found_when_a_terminal_opens():
    installed = []
    bridge = _bridge(which=lambda name: "x" if name in installed else None)
    announced = []
    bridge.terminalHintChanged.connect(lambda: announced.append(True))
    installed.append("muse")
    bridge.addTerminal(0, 0)
    assert announced == [True] and "muse" in bridge.terminalHint
    bridge.terminals.stop_all()


def test_terminals_of_another_workspace_keep_running_and_end_when_it_is_deleted():
    spawn = FakeSpawn()
    bridge = _bridge(spawn=spawn)
    first = bridge.addTerminal(0, 0)
    second_id = bridge.newWorkspace()
    assert bridge.blocks == [] and bridge.terminals.running_count == 1
    assert [(b["id"], b["shown"]) for b in bridge.canvasBlocks] == [(first, False)]   # kept, hidden
    other = bridge.addTerminal(0, 0)
    assert other != first
    assert [(w["name"], w["running"], w["active"]) for w in bridge.workspaces] == [
        ("Principal", 1, False), ("Workspace 2", 1, True)]
    bridge.switchWorkspace("w1")
    assert [b["id"] for b in bridge.blocks] == [first] and not spawn.processes[1].terminated
    bridge.deleteWorkspace(second_id)
    assert spawn.processes[1].terminated and not spawn.processes[0].terminated
    assert len(bridge.canvasBlocks) == 1
    bridge.deleteWorkspace("w1")
    assert "único workspace" in bridge.notice and not spawn.processes[0].terminated
    bridge.terminals.stop_all()


def test_a_note_saved_just_after_switching_goes_to_its_own_workspace():
    bridge = _bridge()
    note = bridge.addNote(0, 0)
    bridge.newWorkspace()
    bridge.setNoteText(note, "texto tardio")
    assert bridge.library.entry("w1").workspace.block(note).text == "texto tardio"
    assert bridge.notice == "" and bridge.workspace.blocks == ()


def test_each_workspace_keeps_its_zoom_and_tabs_change_only_when_needed():
    bridge = _bridge()
    bridge.setViewport(0.5, 10, 20)
    changes = []
    bridge.workspacesChanged.connect(lambda: changes.append(True))
    second = bridge.newWorkspace()
    assert bridge.viewport["zoom"] == 1.0
    bridge.addTerminal(0, 0)
    count = len(changes)
    session = bridge.terminal(bridge.blocks[0]["id"])
    session._set_state(TerminalState.WAITING)
    assert len(changes) == count                       # waiting or working: the tab is the same
    assert bridge.renameWorkspace(second, "Loja") and not bridge.renameWorkspace(second, "principal")
    bridge.switchWorkspace("w1")
    assert bridge.viewport == {"zoom": 0.5, "x": 10.0, "y": 20.0}
    bridge.terminals.stop_all()


def test_screen_switches_workspaces_and_shows_no_link_button():
    bridge = _bridge()
    note = bridge.addNote(0, 0)
    widget, messages = _screen(bridge)
    root = widget.rootObject()
    assert _find(root, "linkButton") is None
    _find(root, "newWorkspaceButton").clicked.emit()
    _app().processEvents()
    assert _find(root, "block_" + note) is None and _find(root, "workspaceBar").property("editing") == "w2"
    assert _find(root, "workspace_w2") is not None
    bridge.setViewport(0.5, 0, 0)
    bridge.switchWorkspace("w1")
    _app().processEvents()
    assert _find(root, "block_" + note) is not None and root.property("zoom") == 1.0
    _find(root, "deleteWorkspaceButton").clicked.emit()
    assert len(bridge.workspaces) == 2                 # asks first
    _find(root, "confirmDeleteWorkspaceButton").clicked.emit()
    assert [w["id"] for w in bridge.workspaces] == ["w2"] and messages == []
    widget.deleteLater()
