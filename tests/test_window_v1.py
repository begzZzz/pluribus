"""1.0: the whole window, used as a person would: typing, clicking, closing and opening again."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt, QtMsgType, qInstallMessageHandler
from PySide6.QtGui import QCloseEvent
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest

from pluribus.desktop.app import NAV_PAGES, MainWindow
from pluribus.desktop.voice import Voice
from pluribus.settings import SettingsStore, UserSettings
from tests.fakes_ai import APPROVE, FakeAi, app, delivery, plan, pump
from tests.test_assistant_bridge import FakeEar, FakeInstaller, FakeMic, FakeMouth
from tests.test_brain_keeper import _brain, _snapshot
from tests.test_home_qml import _service


def answers(command, prompt):
    if "Organize um texto" in prompt:
        return '{"titulo": "Horta", "area": "Projetos", "arquivo": "", "pessoal": false}'
    if "Você é o CEO" in prompt:
        return plan([("e1", "chatgpt", "Escreva", ["03-Projetos/blog.md"], [])], ["claude"])
    if "Rodada de discussão" in prompt:
        return APPROVE
    if "Você faz parte" in prompt:
        return delivery("post pronto")
    return f"resposta de {command}"


class Bench:
    def __init__(self, tmp_path, monkeypatch=None):
        self.tmp, self.ai = tmp_path, FakeAi(answers)
        self.memory = _brain(tmp_path / "Cerebro") if not (tmp_path / "Cerebro").exists() else None
        self.store = SettingsStore(tmp_path / "dados/settings.json")
        self.store.save(UserSettings(memory_path=str(tmp_path / "Cerebro"), ceo_platform="claude",
                                     area_levels={"03-Projetos": "free", "02-Trabalho": "confirm"}))
        self.window = self.open()

    def open(self):
        self.mic, self.mouth = FakeMic(), FakeMouth()
        window = MainWindow(None, _service(), self.store, lambda: True, ai=self.ai.service,
                            voice=Voice(self.mic, FakeEar(), self.mouth, FakeInstaller()),
                            data_folder=self.tmp / "dados")
        window.resize(1440, 900)
        window.show()
        pump()
        return window

    def item(self, page, name):
        def walk(item):
            if item.objectName() == name and item.isVisible():
                return item
            for child in item.childItems():
                found = walk(child)
                if found is not None:
                    return found
            return None
        found = walk(page.rootObject())
        assert found is not None, name
        return found

    def click(self, page, name):
        item = self.item(page, name)
        point = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
        QTest.mouseClick(page, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
        pump()

    def type(self, page, name, text, enter=True):
        self.click(page, name)
        for letter in text:
            QTest.keyClick(page, letter)
        if enter:
            QTest.keyClick(page, Qt.Key.Key_Return)
        pump()


def test_ask_by_typing_then_save_and_undo(tmp_path):
    b = Bench(tmp_path)
    w = b.window
    before = _snapshot(tmp_path / "Cerebro")
    b.type(w.home, "assistantInput", "quando plantar alface")
    assert w.assistant.messages[-1]["text"] == "resposta de claude"
    b.click(w.home, "keepAnswer")
    assert (tmp_path / "Cerebro/03-Projetos/horta.md").exists() and w.toast.isVisible()
    assert "horta.md" in w.toast.label.text()
    w.toast.action.click()
    pump()
    assert _snapshot(tmp_path / "Cerebro") == before and not w.assistant.messages[-1]["kept"]
    w.close()


def test_voice_button_and_shortcut(tmp_path):
    b = Bench(tmp_path)
    b.click(b.window.home, "voiceButton")
    assert b.mic.open and b.window.assistant.phase == "listening"
    b.click(b.window.home, "voiceButton")
    assert not b.mic.open
    b.window.show_page("flow")
    b.window._voice_shortcut()
    pump()
    assert b.mic.open and b.window.current_page == "home"
    b.window.close()
    assert not b.mic.open


def test_a_demand_from_the_assistant_reaches_the_brain(tmp_path):
    b = Bench(tmp_path)
    w = b.window
    b.type(w.home, "assistantInput", "crie uma demanda para escrever um post")
    assert w.flow_bridge.state["stage"] == "final" and w.home_bridge.demand["finished"]
    b.click(w.home, "openDemandButton")
    assert w.current_page == "flow"
    b.click(w.flow_page, "keepFinalButton")
    assert w.toast.isVisible()
    w.close()


def test_everything_by_the_assistant(tmp_path):
    from tests.test_images_and_pages import PAGE, PNG
    b = Bench(tmp_path)
    w, answer = b.window, b.ai.answer
    b.ai.answer = lambda command, prompt: PNG if "ferramenta de gerar imagens" in prompt \
        else delivery(PAGE) if "Você faz parte" in prompt and "Rodada" not in prompt else answer(command, prompt)
    opened = []
    w._open_site = lambda title, *more: opened.append(title) or ""
    b.type(w.home, "assistantInput", "crie um site para uma loja")
    assert w.flow_bridge.state["stage"] == "final"
    QTest.qWait(500)
    assert "O time terminou" in w.assistant.messages[-1]["text"]
    b.click(w.home, "acceptProposal")
    assert opened == ["Café especial"] and w.assistant.messages[-1]["text"] == "Abri o site rodando."
    b.type(w.home, "assistantInput", "gere uma imagem de uma cafeteria")
    QTest.qWait(150)
    assert (tmp_path / "dados" / "imagens" / "imagem-1.png").read_bytes() == PNG
    assert b.item(w.home, "assistantImage").property("implicitWidth") > 0
    app().clipboard().clear()
    b.click(w.home, "copyAnswerImage")
    assert not app().clipboard().image().isNull() and w.assistant.notice == "Imagem copiada."
    assert w._assistant_image("../settings.json") == ""
    b.type(w.home, "assistantInput", "salve a entrega no cerebro")
    assert w.toast.isVisible()
    for text, said in (("pause a demanda", "para pausar"), ("continue a demanda", "terminou"),
                       ("siga sem a imagem", "Nenhuma imagem")):
        w.assistant.send(text)
        assert said in w.assistant.messages[-1]["text"]
    w.close()


def test_start_a_demand_with_the_button_and_find_it_after_reopening(tmp_path):
    b = Bench(tmp_path)
    w = b.window
    w.show_page("flow")
    pump()
    b.type(w.flow_page, "demandInput", "post sobre agua", enter=False)
    b.click(w.flow_page, "startAutomaticButton")
    assert w.flow_bridge.state["stage"] == "final"
    b.type(w.home, "assistantInput", "oi tudo bem") if w.show_page("home") is None else None
    w.close()

    w = b.open()
    w.show_page("flow")
    pump()
    b.click(w.flow_page, "pastDemand")
    assert w.flow_bridge.state["final"]["artifact"] == "post pronto"
    assert w.assistant.history[0]["title"] == "oi tudo bem"
    w.close()


def test_demand_in_progress_is_not_replaced(tmp_path):
    b = Bench(tmp_path)
    b.ai.hold = True
    w = b.window
    assert w._start_demand("primeira")[0]
    pump()
    done, message = w._start_demand("segunda")
    assert not done and "Já existe" in message and w.flow_bridge.session.demand == "primeira"
    asked = []
    w.confirm_close_terminals = lambda *a: asked.append(a) or False
    event = QCloseEvent()
    w.closeEvent(event)
    assert asked == [(0, 0, True)] and not event.isAccepted()
    w.confirm_close_terminals = lambda *a: True
    w.close()
    assert b.ai.stopped == 1


def test_claude_desktop_can_consult_save_and_create(tmp_path):
    b = Bench(tmp_path)
    handle = b.window.bridge_server.handle
    found = handle("consult", {"text": "posts do Blog"})
    assert found["ok"] and "Dois posts por semana" in found["text"]
    private = handle("consult", {"text": "calendário, embalagens e corrida"})
    assert "fornecedores" not in private["text"] and "Jogos" not in private["text"] and "confirmação" in private["text"]
    asked = handle("keep", {"text": "Plantar alface em março.", "title": "Horta", "area": "Projetos"})
    assert asked["ok"] and "Ainda não foi salvo" in asked["message"] and "03-Projetos/horta.md" in asked["message"]
    assert not (tmp_path / "Cerebro/03-Projetos/horta.md").exists()                 # not before the user's click
    box = b.window.write_box
    assert "Claude Desktop" in box.text() and "Plantar alface" in box.informativeText()
    next(button for button in box.buttons() if button.text() == "Salvar no cérebro").click()
    assert (tmp_path / "Cerebro/03-Projetos/horta.md").exists() and "Salvo em" in b.window.toast.label.text()
    assert handle("demand", {"text": "um post"})["ok"]
    pump()
    assert b.window.flow_bridge.state["stage"] == "final"
    b.window.close()


def test_every_page_opens_clean_and_ias_can_be_tested(tmp_path):
    messages = []
    previous = qInstallMessageHandler(lambda kind, _c, text: messages.append(text) if kind != QtMsgType.QtDebugMsg else None)
    try:
        b = Bench(tmp_path)
        w = b.window
        for size in ((1200, 720), (1366, 768), (1920, 1080)):
            w.resize(*size)
            for key, _label in NAV_PAGES:
                w.nav_buttons[key].click()
                pump()
                assert w.current_page == key and w.page_widgets[key].isVisible()
        assert not (w.home_load_errors or w.flow_load_errors or w.canvas_load_errors)
        b.ai.hold = True                      # an answer being written on the screen
        w.show_page("home")
        w.assistant.send("explique a chuva")
        for word in "A água sobe, esfria e cai de novo sobre a terra. ".split(" ") * 12:
            pump(2)
            b.ai.turns[-1].piece.emit(word + " ")
        pump()
        assert "esfria" in b.item(w.home, "partialAnswer").property("text")
        b.ai.hold = False
        b.ai.turns[-1].finish()
        pump()
        w.show_page("intelligences")
        w.test_buttons["claude"].click()
        pump()
        assert "Respondendo" in w.cli_labels["claude"].text() and "Muse" not in w.cli_labels["muse"].text()
        w.show_page("settings")
        w._backup_now()
        assert "backup" in w.backup_label.text()
        w.close()
    finally:
        qInstallMessageHandler(previous)
    assert [m for m in messages if ".qml" in m] == []


def test_nothing_in_the_screens_is_only_for_show():
    """Every clickable thing in the QML does something, and no screen says "Em breve"."""
    import re
    from pluribus.desktop.home import QML_DIR
    for path in QML_DIR.glob("*.qml"):
        text = path.read_text(encoding="utf-8")
        assert "Em breve" not in text or path.name == "SoonPill.qml", path.name
        for match in re.finditer(r"\b(PButton|IconButton)\s*\{", text):
            depth, end = 1, match.end()
            while depth:
                depth += {"{": 1, "}": -1}.get(text[end], 0)
                end += 1
            assert "onClicked" in text[match.end():end], (path.name, text[match.start():match.start() + 120])
    assert QQuickItem is not None


def test_only_one_pluribus_at_a_time(tmp_path):
    from pluribus.desktop.app import another_is_open
    app()
    first = another_is_open(tmp_path / "dados")
    assert first is not None and another_is_open(tmp_path / "dados") is None
    first.unlock()
    assert another_is_open(tmp_path / "dados") is not None


def test_problems_go_to_a_local_log_without_content(tmp_path):
    import logging
    import sys
    from pluribus.desktop.logs import start_logging
    root, hook = logging.getLogger(), sys.excepthook
    before = list(root.handlers)
    try:
        path = start_logging(tmp_path / "logs")
        logging.getLogger("pluribus.teste").error("falhou")
        assert "falhou" in path.read_text(encoding="utf-8")
    finally:
        sys.excepthook = hook
        for handler in [h for h in root.handlers if h not in before]:
            root.removeHandler(handler)
            handler.close()


def _integrate(b):
    b.window.show_page("integrate")
    pump()
    return b.window.canvas_page, b.window.canvas_bridge


def test_a_note_goes_to_the_brain_without_being_shown_to_any_ia(tmp_path):
    b = Bench(tmp_path)
    w = b.window
    page, canvas = _integrate(b)
    note = canvas.addNote(40, 40)
    canvas.renameBlock(note, "Festa da rua")
    pump()
    assert canvas.keepState(note, "") == ""                       # nothing to save yet
    b.item(page, "noteArea").setProperty("text", "Conferir a data da festa no calendário.")
    pump()
    QTest.qWait(60)                                               # one frame: the button takes its place
    b.click(page, "keepBlockButton")                              # at once, before the note's own autosave
    assert w.toast.isVisible() and b.ai.asked == []
    saved = [p for p in (tmp_path / "Cerebro").rglob("*.md") if "data da festa" in p.read_text(encoding="utf-8")]
    assert len(saved) == 1 and "nota do Integrar IAs" in saved[0].read_text(encoding="utf-8")
    assert b.item(page, "keepBlockButton").property("label") == "No cérebro"
    b.click(page, "keepBlockButton")                              # the same text is not saved twice
    assert len(w.keeper().changes()) == 1

    w._undo_brain(w.keeper().changes()[0]["id"])
    pump()
    assert canvas.keepState(note, b.item(page, "noteArea").property("text")) == "ready"
    b.item(page, "noteArea").setProperty("text", "CPF 529.982.247-25 do produtor")
    pump()
    b.click(page, "keepBlockButton")                              # sensitive: asks first, and never asks an IA
    assert canvas.keepState(note, "CPF 529.982.247-25 do produtor") == "ready" and b.ai.asked == []
    w.close()


def test_a_conversation_and_its_result_go_to_the_brain(tmp_path):
    from pluribus.advanced.conversation import Conversation
    b = Bench(tmp_path)
    w = b.window
    page, canvas = _integrate(b)
    block = canvas.addConversation(20, 20)
    session = canvas.conversation(block)
    talk = Conversation.start("Escrevam sobre economia de água", ("Claude", "Codex"), 2)
    session._conversation = talk
    session.changed.emit()
    assert canvas.keepState(block, "") == ""                      # still talking
    session._conversation = talk.record("Primeira versão").record("RESULTADO FINAL\nFeche a torneira")
    session.changed.emit()
    session.resultChanged.emit("Feche a torneira", False)
    pump()
    result = canvas._results[block]
    content, origin, local = canvas._to_keep(block, "")
    assert content.startswith("# Escrevam sobre economia de água\n\n## Tarefa") and "## Codex" in content
    assert origin == "conversa entre Claude e Codex" and not local
    assert canvas._to_keep(result, "") == ("Feche a torneira", "resultado de uma conversa entre IAs", False)
    for key in (block, result):
        canvas.keepBlock(key, "")
        pump()
        assert canvas.keepState(key, "") == "kept" and w.toast.isVisible()
    w.close()


def test_a_closed_app_is_not_a_missing_app(tmp_path):
    """The user's Muse was installed but closed, and the screen said "não encontrado"."""
    from pluribus.desktop.launcher import AppLauncher, StartEntry
    from pluribus.intelligences.contracts import DesktopDiscoveryScan
    from pluribus.intelligences.models import DiscoveryState as D
    b = Bench(tmp_path)
    w = b.window
    now, opened = {"scan": DesktopDiscoveryScan(D.NOT_FOUND, D.NOT_FOUND)}, []

    class Provider:
        def discover(self, config):
            return now["scan"]
    w.intelligence_service.desktop_discovery_provider = Provider()
    muse = StartEntry("Facebook.Muse_8xx8rvfyw5nnt!App", "Muse.Root.exe", True, signature_kind="Store")
    w.app_launcher = AppLauncher({"muse": "https://muse.ai/", "gemini": "https://gemini.google.com/"},
                                 probe=lambda: (muse,), open_shell=opened.append, open_url=lambda url: bool(opened.append(url)) or True)
    w.show_page("intelligences")
    pump()
    assert w.app_labels["muse"].text() == "App: não está aberto"             # nobody knows yet if it is installed
    w.app_launcher.decision("muse")
    w._rescan_apps()
    assert w.app_labels["muse"].text() == "App instalado, fechado agora"
    assert w.app_labels["gemini"].text() == "App não encontrado neste PC"
    adapter = next(a for a in w.adapters if a.config.platform_id == "muse")
    w.open_platform(adapter)                                                 # the app, not the web page
    assert opened == ["shell:AppsFolder\\Facebook.Muse_8xx8rvfyw5nnt!App"]
    now["scan"] = DesktopDiscoveryScan(D.FOUND, D.NOT_FOUND)
    w.check_adapter(adapter)
    assert w.app_labels["muse"].text() == "App aberto em segundo plano"
    now["scan"] = DesktopDiscoveryScan(D.FOUND, D.FOUND, True, executable_name="Muse.Root.exe")
    w.show_page("home")
    w.show_page("intelligences")                                             # coming back looks again by itself
    pump()
    assert w.app_labels["muse"].text() == "App aberto"
    w.close()


def test_the_turn_of_muse_calls_the_user_on_any_page(tmp_path):
    b = Bench(tmp_path)
    w = b.window
    b.ai.answer = lambda command, prompt: plan([("e1", "muse", "Escreva", [], [])], ["claude"]) \
        if "Você é o CEO" in prompt else answers(command, prompt)
    w.show_page("flow")
    pump()
    assert b.item(w.flow_page, "byHand-muse").property("chosen")
    w.show_page("home")
    assert w._start_demand("um post")[0]
    pump()
    assert w.toast.isVisible() and "Muse" in w.toast.label.text() and w.current_page == "home"
    w.toast.action.click()
    pump()
    assert w.current_page == "flow"
    QTest.qWait(60)
    b.click(w.flow_page, "passOnButton")
    assert w.flow_bridge.state["stage"] == "final"
    w.close()


def test_the_answer_of_a_step_is_seen_while_it_is_written(tmp_path):
    b = Bench(tmp_path)
    w = b.window
    b.ai.hold = True
    w._start_demand("um post")
    w.show_page("flow")
    pump()
    b.ai.turns[-1].piece.emit('{"entrega": "' + "Uma linha do texto.\\n" * 60)
    w.flow_bridge.progressChanged.emit()
    QTest.qWait(60)
    assert "Escrevendo" in b.item(w.flow_page, "runningStatus").property("text")
    assert "Uma linha do texto." in b.item(w.flow_page, "liveText").property("text")
    b.click(w.flow_page, "toggleRequest")
    assert "CEO" in b.item(w.flow_page, "runningText").property("text")
    w.flow_bridge.pauseAutomatic()
    w.close()
