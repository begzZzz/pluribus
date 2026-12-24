"""0.7c: requests for Claude through the Claude Desktop extension, inside the demand flow."""
import base64
import os
import threading
import time
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402

from pluribus.bridge import McpOutbox, pipe_name  # noqa: E402
from pluribus.bridge.client import BridgeClient  # noqa: E402
from pluribus.desktop.flow import FlowBridge, FlowContext, create_flow_widget  # noqa: E402
from pluribus.orchestration import AreaLevel  # noqa: E402
from pluribus.settings import UserSettings  # noqa: E402

from test_flow_screen import FORBIDDEN, TEAM, _app, _items, _memory, _png, _texts, _window, plan_text  # noqa: E402


class ExtensionHarness:
    """Claude is the CEO; the user chose the extension for Claude."""

    def __init__(self, root, ceo="claude", ready=True, mode="extension"):
        self.memory = _memory(root)
        self.opened = []
        self.ready = ready
        self.mode = mode
        self.outbox = McpOutbox()
        self.bridge = FlowBridge(FlowContext(
            memory=lambda: self.memory,
            area_levels=lambda: {"Projetos": AreaLevel.FREE, "Estilo": AreaLevel.CONFIRM},
            team=lambda: TEAM,
            saved_ceo=lambda: ceo,
            save_ceo=lambda pid: None,
            open_app=lambda pid: self.opened.append(pid) or (True, "App oficial aberto."),
            outbox=self.outbox,
            claude_delivery=lambda: self.mode,
            extension_ready=lambda: self.ready,
        ), _app().clipboard())

    @property
    def state(self):
        return self.bridge.state

    def claude_answers(self, text):
        """What the extension does: take the released request, then answer it."""
        taken = self.outbox.handle("take", {})
        assert taken["ok"], taken
        return self.outbox.handle("answer", {"package_id": taken["package_id"], "text": text})


def _clipboard_marker():
    _app().clipboard().setText("algo que o usuário copiou antes")
    _app().processEvents()


def test_claude_request_goes_to_the_extension_and_the_answer_comes_back(tmp_path):
    h = ExtensionHarness(tmp_path)
    h.bridge.startDemand("Criar um post")
    assert h.state["useExtension"] and h.outbox.item is None  # nothing is offered before approval
    _clipboard_marker()
    h.bridge.approveAndSend(True)
    assert h.state["stage"] == "waiting" and h.state["viaExtension"] and not h.state["extensionTaken"]
    assert "pegue o pedido do Pluribus" in h.state["instruction"] and h.opened == ["claude"]
    assert _app().clipboard().text() == "algo que o usuário copiou antes"  # the clipboard is not used
    assert h.outbox.item.text == h.state["package"]["text"] and h.outbox.item.title == "Pedido de plano ao CEO"
    taken = h.outbox.handle("take", {})
    assert h.state["extensionTaken"] and "pegou o pedido" in h.state["notice"]
    done = h.outbox.handle("answer", {"package_id": taken["package_id"], "text": plan_text()})
    assert done["ok"] and h.state["stage"] == "plan" and "recebida" in h.state["notice"]
    assert h.outbox.item is None and not h.state["viaExtension"]


def test_only_claude_requests_use_the_extension(tmp_path):
    h = ExtensionHarness(tmp_path, ceo="chatgpt")
    h.bridge.startDemand("Criar um post")
    assert not h.state["useExtension"]
    h.bridge.approveAndSend(True)
    assert h.outbox.item is None and not h.state["viaExtension"]
    assert _app().clipboard().text() == h.state["package"]["text"]  # assisted, as before


def test_assisted_choice_or_closed_bridge_keep_the_copy_and_paste(tmp_path):
    h = ExtensionHarness(tmp_path, mode="assisted")
    h.bridge.startDemand("Criar um post")
    assert not h.state["useExtension"]
    h.bridge.approveAndSend(True)
    assert h.outbox.item is None and _app().clipboard().text() == h.state["package"]["text"]

    h = ExtensionHarness(tmp_path, ready=False)
    h.bridge.startDemand("Criar um post")
    h.bridge.approveAndSend(True)
    assert h.outbox.item is None and not h.state["viaExtension"]
    assert "não está aberta" in h.state["notice"] and _app().clipboard().text() == h.state["package"]["text"]


def test_plan_b_moves_the_same_request_to_the_assisted_delivery(tmp_path):
    h = ExtensionHarness(tmp_path)
    h.bridge.startDemand("Criar um post")
    h.bridge.approveAndSend(True)
    h.outbox.handle("take", {})
    h.bridge.useAssistedInstead()
    assert h.outbox.item is None and not h.state["viaExtension"] and h.state["waiting"]
    assert _app().clipboard().text() == h.state["package"]["text"] and "Ctrl+V" in h.state["instruction"]
    late = h.outbox.handle("answer", {"package_id": h.state["package"]["id"], "text": plan_text()})
    assert not late["ok"]  # the extension can no longer answer this request
    _app().clipboard().setText(plan_text())
    _app().processEvents()
    assert h.state["stage"] == "plan"


def test_late_or_wrong_answers_are_refused(tmp_path):
    h = ExtensionHarness(tmp_path)
    h.bridge.startDemand("Criar um post")
    h.bridge.approveAndSend(True)
    package_id = h.outbox.handle("take", {})["package_id"]
    assert not h.outbox.handle("answer", {"package_id": "p999", "text": "x"})["ok"]
    h.bridge.reset()
    refused = h.outbox.handle("answer", {"package_id": package_id, "text": plan_text()})
    assert not refused["ok"] and h.bridge.session is None and h.outbox.item is None


def test_manual_paste_still_works_while_waiting_for_the_extension(tmp_path):
    h = ExtensionHarness(tmp_path)
    h.bridge.startDemand("Criar um post")
    h.bridge.approveAndSend(True)
    h.bridge.submitManual(plan_text())
    assert h.state["stage"] == "plan" and h.outbox.item is None


def test_images_of_earlier_steps_go_with_the_request(tmp_path):
    h = ExtensionHarness(tmp_path)
    h.bridge.startDemand("Post com imagem")
    h.bridge.approveAndSend(True)
    h.claude_answers(plan_text(resumo="Imagem e legenda",
                               etapas=[{"id": "e1", "ia": "ChatGPT", "tipo": "imagem", "tarefa": "Imagem"},
                                       {"id": "e2", "ia": "Claude", "tarefa": "Legenda", "usa": ["e1"]}],
                               revisores=["Gemini", "Claude"]))
    h.bridge.startExecution()
    h.bridge.approveAndSend(True)  # ChatGPT's image step: assisted
    assert h.outbox.item is None
    png = _png()
    _app().clipboard().setImage(QImage.fromData(png, "PNG"))
    _app().processEvents()
    h.bridge.approveAndSend(True)  # Claude's caption step: extension, with the image
    taken = h.outbox.handle("take", {})
    assert [image["label"] for image in taken["images"]] == ["imagem da etapa 1"]
    assert QImage.fromData(base64.b64decode(taken["images"][0]["png_base64"]), "PNG").width() == 300
    h.outbox.handle("answer", {"package_id": taken["package_id"],
                               "text": '```json\n{"entrega": "Legenda pronta", "observacoes": ""}\n```'})
    assert h.state["stage"] == "package" and "rodada 1" in h.state["package"]["title"]


def test_waiting_screen_for_the_extension(tmp_path):
    h = ExtensionHarness(tmp_path)
    widget, errors = create_flow_widget(h.bridge)
    assert widget is not None, errors
    widget.resize(1170, 900)
    widget.show()
    h.bridge.startDemand("Criar um post")
    _app().processEvents()
    assert any(t == "Aprovar e liberar para o Claude" for t in _texts(widget))
    h.bridge.approveAndSend(True)
    _app().processEvents()
    names = {item.objectName(): item for item in _items(widget.rootObject()) if item.objectName()}
    assert names["useAssistedButton"].isVisible() and not names["copyAgainButton"].isVisible()
    assert "ainda não pegou" in names["extensionStatus"].property("text")
    h.outbox.handle("take", {})
    _app().processEvents()
    assert "pegou o pedido" in names["extensionStatus"].property("text")
    joined = " | ".join(t for t in _texts(widget) if "<<<" not in t).casefold()
    assert not any(claim in joined for claim in FORBIDDEN), joined
    widget.close()


# ----- main window: the choice in Configurações opens and closes the bridge --------------------------

def test_settings_choice_opens_the_bridge_only_for_the_extension(tmp_path, monkeypatch):
    from pluribus.desktop import app as app_module
    name = f"{pipe_name()}-teste-{uuid.uuid4().hex[:8]}"
    original = app_module.BridgeServer
    monkeypatch.setattr(app_module, "BridgeServer",
                        lambda outbox, name=None, parent=None, _n=name, **more:
                        original(outbox, name=_n, parent=parent, **more))
    window, store = _window(tmp_path, UserSettings(ceo_platform="claude"))
    assert not window.bridge_server.listening and window.claude_delivery_combo.currentData() == "assisted"
    window._set_claude_delivery("extension")
    assert window.bridge_server.listening and store.load().settings.claude_delivery == "extension"
    assert "pegue o pedido do Pluribus" in window.claude_delivery_hint.text()

    result = {}
    thread = threading.Thread(target=lambda: result.setdefault("status", BridgeClient(name, timeout_s=10).status()))
    thread.start()
    deadline = time.monotonic() + 20
    while thread.is_alive() and time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.005)
    thread.join(1)
    assert result["status"] == {"ok": True, "pending": False, "message": result["status"]["message"]}

    window._set_claude_delivery("assisted")
    assert not window.bridge_server.listening and store.load().settings.claude_delivery == "assisted"
    window.close()
    _app().processEvents()


def test_claude_delivery_is_saved_and_a_strange_value_falls_back_to_assisted(tmp_path):
    import json
    from pluribus.settings import SettingsStore
    store = SettingsStore(tmp_path / "settings.json")
    store.save(UserSettings(claude_delivery="extension"))
    assert store.load().settings.claude_delivery == "extension"
    data = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    data["claude_delivery"] = "automatico"
    (tmp_path / "settings.json").write_text(json.dumps(data), encoding="utf-8")
    loaded = store.load()
    assert loaded.settings.claude_delivery == "assisted" and "invalid_claude_delivery" in loaded.problems


def test_saved_extension_choice_comes_back(tmp_path):
    window, _ = _window(tmp_path, UserSettings(claude_delivery="extension"))
    try:
        assert window.claude_delivery_combo.currentData() == "extension"
    finally:
        window.close()
        _app().processEvents()
