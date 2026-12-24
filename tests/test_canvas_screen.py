"""0.8c: the "Integrar IAs" canvas screen, its bridge and its place in the main window."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QObject, QtMsgType, qInstallMessageHandler  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pluribus.advanced.workspace import BlockKind, InMemoryWorkspaceStore, Workspace, WorkspaceStore  # noqa: E402
from pluribus.desktop.canvas import CanvasBridge, create_canvas_widget  # noqa: E402

DEMAND = {"phase": "planejamento", "edges": [{"from": "demanda", "to": "ceo"}], "nodes": [
    {"id": "demanda", "kind": "demanda", "title": "Demanda", "subtitle": "Post", "state": "concluido",
     "stateLabel": "Concluído", "column": 0, "row": 0.0, "platform": "", "step": "", "package": "",
     "files": 0, "pendingFiles": 0, "hasImage": False, "detail": ""},
    {"id": "ceo", "kind": "ceo", "title": "CEO · Claude", "subtitle": "Plano", "state": "aguardando_aprovacao",
     "stateLabel": "Espera sua aprovação", "column": 1, "row": 0.0, "platform": "claude", "step": "",
     "package": "p1", "files": 0, "pendingFiles": 0, "hasImage": False, "detail": ""},
]}


def _app():
    return QApplication.instance() or QApplication([])


class _Warnings:
    def __enter__(self):
        self.messages = []
        self._previous = qInstallMessageHandler(
            lambda kind, context, text: self.messages.append(text)
            if kind != QtMsgType.QtDebugMsg and not text.startswith("QFontDatabase") else None)  # fonts: test env only
        return self

    def __exit__(self, *exc):
        qInstallMessageHandler(self._previous)


class _FailingStore(InMemoryWorkspaceStore):
    def save(self, workspace):
        raise OSError("disco cheio")


def _bridge(store=None, demand=None):
    return CanvasBridge(store or InMemoryWorkspaceStore(), lambda: demand)


def _find(item, name):
    """Search the visual tree (Repeater items have no QObject parent, so findChild misses them)."""
    if item.objectName() == name:
        return item
    for child in item.childItems():
        found = _find(child, name)
        if found is not None:
            return found
    return None


def _settle():
    for _ in range(5):
        QApplication.processEvents()


# ----- bridge ---------------------------------------------------------------------------------

def test_bridge_adds_moves_and_saves_blocks():
    _app()
    store = InMemoryWorkspaceStore()
    bridge = _bridge(store)
    changes = []
    bridge.blocksChanged.connect(lambda: changes.append(1))
    note = bridge.addNote(10, 20)
    assert note == "b1" and bridge.blocks[0]["kind"] == "nota"
    bridge.moveBlock(note, 50, 60)
    bridge.resizeBlock(note, 400, 300)
    bridge.renameBlock(note, "Ideias")
    bridge.setNoteText(note, "prazo sexta")
    saved = store.load().workspace.block(note)
    assert (saved.x, saved.y, saved.width, saved.height, saved.title, saved.text) == (50, 60, 400, 300, "Ideias",
                                                                                       "prazo sexta")
    assert len(changes) == 4  # typing in a note does not rebuild the blocks
    assert bridge.addDemand(0, 0) == "b2" and bridge.hasDemandBlock
    assert bridge.addDemand(0, 0) == "" and "Só cabe um bloco de demanda" in bridge.notice
    bridge.dismissNotice()
    bridge.removeBlock(note)
    assert [block["id"] for block in bridge.blocks] == ["b2"]


def test_invalid_move_is_refused_and_announced():
    _app()
    bridge = _bridge()
    bridge.addNote(0, 0)
    changes = []
    bridge.blocksChanged.connect(lambda: changes.append(1))
    bridge.moveBlock("b1", 1e9, 0)
    assert bridge.blocks[0]["x"] == 0 and bridge.notice and changes == [1]


def test_viewport_is_saved_after_a_pause_or_on_close(tmp_path):
    _app()
    store = WorkspaceStore(tmp_path / "workspace.json")
    bridge = _bridge(store)
    for step in range(20):
        bridge.setViewport(1.0 + step * 0.01, step, step)
    assert not store.path.exists()  # still waiting for the pause
    bridge.flush()
    view = store.load().workspace.viewport
    assert (view.zoom, view.x, view.y) == (1.19, 19.0, 19.0)


def test_save_failure_keeps_working_with_a_notice():
    _app()
    bridge = _bridge(_FailingStore())
    assert bridge.addNote(0, 0) == "b1"
    assert len(bridge.blocks) == 1 and "Não foi possível salvar" in bridge.notice


def test_damaged_file_is_explained(tmp_path):
    _app()
    path = tmp_path / "workspace.json"
    path.write_text("{ quebrado", encoding="utf-8")
    bridge = _bridge(WorkspaceStore(path))
    assert bridge.blocks == [] and "danificado" in bridge.notice


def test_demand_refresh_and_open_demands():
    _app()
    current = {"graph": None}
    bridge = CanvasBridge(InMemoryWorkspaceStore(), lambda: current["graph"])
    assert bridge.demand == {}
    current["graph"] = DEMAND
    bridge.refreshDemand()
    assert [node["id"] for node in bridge.demand["nodes"]] == ["demanda", "ceo"]
    opened = []
    bridge.openDemandsRequested.connect(lambda: opened.append(1))
    bridge.openDemands()
    assert opened == [1]


# ----- screen ---------------------------------------------------------------------------------

def test_screen_loads_without_warnings_and_keeps_blocks_alive():
    _app()
    workspace, _ = Workspace().add(BlockKind.NOTE, 0, 0, title="Lembrete")
    workspace = workspace.set_note_text("b1", "texto salvo")
    bridge = _bridge(InMemoryWorkspaceStore(workspace), DEMAND)
    with _Warnings() as warnings:
        widget, errors = create_canvas_widget(bridge)
        assert widget is not None, errors
        widget.resize(1200, 800)
        widget.show()
        _settle()
        root = widget.rootObject()
        note = _find(root, "block_b1")
        assert note is not None and note.property("noteText") == "texto salvo"
        bridge.moveBlock("b1", 120, 80)
        _settle()
        assert _find(root, "block_b1") is note  # updated in place, not recreated
        assert note.property("x") == 120
        bridge.addDemand(300, 0)
        _settle()
        assert _find(root, "mapNode_ceo") is not None
        assert root.findChild(QObject, "addDemandButton").property("enabled") is False
        assert root.findChild(QObject, "addTerminalButton").property("enabled") is False
        bridge.removeBlock("b1")
        _settle()
        assert _find(root, "block_b1") is None
        widget.close()
    assert warnings.messages == []


def test_zoom_label_follows_the_viewport():
    _app()
    bridge = _bridge()
    widget, errors = create_canvas_widget(bridge)
    assert widget is not None, errors
    widget.resize(1200, 800)
    widget.show()
    _settle()
    root = widget.rootObject()
    root.zoomAt(2.0, 0, 0)
    _settle()
    assert root.findChild(QObject, "zoomLabel").property("text") == "200%"
    assert bridge.viewport["zoom"] == 2.0
    root.zoomAt(100.0, 0, 0)  # clamped
    assert bridge.viewport["zoom"] == 2.0
    widget.close()


# ----- main window ----------------------------------------------------------------------------

def test_main_window_opens_integrar_ias_from_nav_and_home(tmp_path):
    _app()
    from pluribus.desktop.app import MainWindow
    window = MainWindow()
    assert window.canvas_load_errors == ()
    window.show_page("integrate")
    assert window.current_page == "integrate" and not window.canvas_page.isHidden()
    assert window.nav_buttons["integrate"].isChecked()
    window.show_page("home")
    window._on_home_navigation("integrate")
    assert window.current_page == "integrate"
    window.canvas_bridge.openDemands()
    assert window.current_page == "flow"
    window.close()
