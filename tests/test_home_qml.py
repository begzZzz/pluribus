"""0.5b: the QML home screen, its bridge and its integration in the main window."""
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QtMsgType, qInstallMessageHandler
from PySide6.QtWidgets import QApplication

import pluribus.desktop.app as app_module
from pluribus.desktop.app import MainWindow
from pluribus.desktop.home import HomeBridge, create_home_widget, to_qml
from pluribus.desktop.viewmodels import NavItemVM, build_home_view_model
from pluribus.intelligences.contracts import DesktopDiscoveryScan
from pluribus.intelligences.models import DiscoveryState as D
from pluribus.intelligences.service import IntelligenceCatalogService
from pluribus.memory import MemoryService

FORBIDDEN_CLAIMS = ("conectad", "logad", "online", "sincroniz", "atualizad", "autenticad")


class MixedProvider:
    def discover(self, config):
        return {
            "chatgpt": DesktopDiscoveryScan(D.FOUND, D.FOUND, True, executable_name="ChatGPT.exe"),
            "gemini": DesktopDiscoveryScan(D.NOT_FOUND, D.NOT_FOUND),
            "claude": DesktopDiscoveryScan(D.INDETERMINATE, D.NOT_FOUND),
            "muse": DesktopDiscoveryScan(D.ERROR, D.ERROR),
        }[config.platform_id]


def _app():
    return QApplication.instance() or QApplication([])


def _service():
    service = IntelligenceCatalogService(desktop_discovery_provider=MixedProvider())
    service.refresh()
    return service


def _memory(root: Path) -> MemoryService:
    for folder in ("Trabalho", "Projetos", "Inbox"):
        (root / folder).mkdir()
        (root / folder / "nota.md").write_text("x", encoding="utf-8")
    (root / "Inbox" / "revisar parecer.md").write_text("x", encoding="utf-8")
    return MemoryService(root)


def _qml_texts(widget) -> list[str]:
    texts = []

    def walk(item):
        value = item.property("text")
        if isinstance(value, str) and value.strip() and item.property("visible"):
            texts.append(value)
        for child in item.childItems():
            walk(child)

    walk(widget.rootObject())
    return texts


def _load(bridge):
    messages = []
    previous = qInstallMessageHandler(
        lambda kind, _ctx, msg: messages.append(msg) if kind != QtMsgType.QtDebugMsg else None)
    try:
        widget, errors = create_home_widget(bridge)
        assert widget is not None, errors
        widget._bridge = bridge  # the widget does not own the bridge; keep it alive like MainWindow does
        widget.resize(1600, 940)
        widget.show()
        _app().processEvents()
    finally:
        qInstallMessageHandler(previous)
    return widget, [m for m in messages if "qml" in m.casefold() or "Qt Quick" in m]


def test_to_qml_converts_dataclasses_and_tuples():
    value = to_qml((NavItemVM("home", "Início", True),))
    assert isinstance(value, list) and isinstance(value[0], dict)
    assert value[0]["key"] == "home" and value[0]["label"] == "Início" and value[0]["enabled"] is True


def test_bridge_only_forwards_enabled_navigation(tmp_path):
    _app()
    service, memory = _service(), _memory(tmp_path)
    bridge = HomeBridge(lambda: build_home_view_model(service.catalog.all(), memory))
    received = []
    bridge.navigationRequested.connect(received.append)
    bridge.navigate("intelligences")
    bridge.navigate("inexistente")
    bridge.refresh()
    bridge.openDemand()
    assert received == ["intelligences", "refresh", "flow"]


def test_home_renders_real_states_without_warnings_or_false_claims(tmp_path):
    _app()
    service, memory = _service(), _memory(tmp_path)
    widget, warnings = _load(HomeBridge(lambda: build_home_view_model(service.catalog.all(), memory)))
    assert warnings == []
    texts = _qml_texts(widget)
    joined = " | ".join(texts)
    for expected in ("Início", "Suas inteligências", "Demanda agora", "Nenhuma demanda em andamento.",
                     "Pendências (Inbox)", "app: aberto", "app: não está aberto", "app: inconclusivo",
                     "app: erro na verificação", "O que vamos fazer?", "revisar parecer", "Disponível"):
        assert expected in joined, expected
    assert not any(claim in text.casefold() for text in texts for claim in FORBIDDEN_CLAIMS)
    assert str(tmp_path) not in joined  # only the folder name, never the full path
    assert "ChatGPT.exe" not in joined
    assert "Escolha a pasta da sua memória" not in joined
    widget.close()


def test_home_shows_roles_on_cards_and_the_demand_in_progress(tmp_path):
    _app()
    service, memory = _service(), _memory(tmp_path)
    bridge = HomeBridge(lambda: build_home_view_model(service.catalog.all(), memory))
    widget, warnings = _load(bridge)
    received = []
    bridge.navigationRequested.connect(received.append)
    bridge.set_demand({"active": True, "finished": False, "demand": "Post com imagem", "phase": "Etapas em execução",
                       "status": "Aguardando a resposta de Claude.", "done": 1, "total": 2, "yourTurn": False,
                       "roles": {"chatgpt": "CEO · Etapa 1", "claude": "Etapa 2"}})
    _app().processEvents()
    joined = " | ".join(_qml_texts(widget))
    for expected in ("CEO · Etapa 1", "Etapa 2", "Post com imagem", "1 de 2 etapas",
                     "Aguardando a resposta de Claude.", "Continuar a demanda"):
        assert expected in joined, expected
    assert "Nenhuma demanda em andamento." not in joined
    bridge.openDemand()
    assert received == ["flow"] and warnings == []
    widget.close()


def test_home_first_run_asks_for_memory_folder(monkeypatch):
    monkeypatch.delenv("PLURIBUS_MEMORY_PATH", raising=False)
    _app()
    service = _service()
    widget, warnings = _load(HomeBridge(lambda: build_home_view_model(service.catalog.all(), MemoryService(None))))
    assert warnings == []
    joined = " | ".join(_qml_texts(widget))
    assert "Você já tem a pasta do cérebro?" in joined
    assert "Já tenho uma pasta" in joined
    widget.close()


def test_main_window_navigates_from_qml_home(tmp_path):
    app = _app()
    window = MainWindow(_memory(tmp_path), _service())
    assert window.home_is_qml, window.home_load_errors
    window.show()
    app.processEvents()
    assert window.home.isVisible() and not window.nav_panel.isVisible()
    window.home_bridge.navigate("intelligences")
    assert window.intelligence_page.isVisible() and window.nav_panel.isVisible()
    window.home_bridge.navigate("inexistente")
    assert window.intelligence_page.isVisible()
    window.home_bridge.navigate("flow")
    assert window.flow_page.isVisible() and window.nav_buttons["flow"].isChecked()
    window.nav_buttons["home"].click()
    assert window.home.isVisible() and not window.nav_panel.isVisible()
    window.home_bridge.navigate("settings")
    assert window.settings_page.isVisible() and window.nav_buttons["settings"].isChecked()
    window.home_bridge.navigate("memory")
    assert window.memory_page.isVisible() and not window.settings_page.isVisible()
    window.close()


def test_choosing_memory_updates_the_home(tmp_path, monkeypatch):
    monkeypatch.delenv("PLURIBUS_MEMORY_PATH", raising=False)
    _app()
    window = MainWindow(intelligence_service=_service())
    assert window.home_bridge.model["first_run"] is True
    memory_dir = tmp_path / "memoria"
    memory_dir.mkdir()
    _memory(memory_dir)
    monkeypatch.setattr(app_module.QFileDialog, "getExistingDirectory", lambda *a, **k: str(memory_dir))
    window.home_bridge.chooseMemory()
    model = window.home_bridge.model
    assert model["first_run"] is False
    assert model["memory"]["location"] == "memoria"
    assert set(model["areas"]) == {"Trabalho", "Projetos"}
    window.close()


def test_cancelled_folder_choice_changes_nothing(monkeypatch):
    monkeypatch.delenv("PLURIBUS_MEMORY_PATH", raising=False)
    _app()
    window = MainWindow(intelligence_service=_service())
    monkeypatch.setattr(app_module.QFileDialog, "getExistingDirectory", lambda *a, **k: "")
    window.home_bridge.chooseMemory()
    assert not window.memory.configured
    assert window.home_bridge.model["first_run"] is True
    window.close()


def test_window_falls_back_to_classic_home_when_qml_fails(tmp_path, monkeypatch):
    _app()
    monkeypatch.setattr(app_module, "create_home_widget", lambda bridge: (None, ("erro simulado",)))
    window = MainWindow(_memory(tmp_path), _service())
    assert not window.home_is_qml
    assert window.home_load_errors == ("erro simulado",)
    assert window.nav_panel.isVisibleTo(window)
    window.close()
