"""0.6d: the Demandas screen (bridge + QML) and the new settings (CEO, area levels)."""
import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QtMsgType, qInstallMessageHandler  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pluribus.desktop.app import MainWindow  # noqa: E402
from pluribus.desktop.flow import FlowBridge, FlowContext, create_flow_widget  # noqa: E402
from pluribus.desktop.launcher import AppLauncher  # noqa: E402
from pluribus.memory import MemoryService  # noqa: E402
from pluribus.orchestration import AreaLevel  # noqa: E402
from pluribus.settings import InMemorySettingsStore, UserSettings  # noqa: E402

TEAM = {"chatgpt": "ChatGPT", "gemini": "Gemini", "claude": "Claude", "muse": "Muse"}
FORBIDDEN = ("enviad", "conectad", "logad", "online", "sincroniz", "autenticad")


def _app():
    return QApplication.instance() or QApplication([])


def _memory(root: Path) -> MemoryService:
    for folder, name, text in (("Projetos", "post.md", "# Ideia do post\norganização."),
                               ("Estilo", "guia.md", "# Guia de estilo\nTom direto."),
                               ("Trabalho", "parecer.md", "# Parecer sigiloso\nNão sai.")):
        (root / folder).mkdir(exist_ok=True)
        (root / folder / name).write_text(text, encoding="utf-8")
    return MemoryService(root, layout="generic")


class Harness:
    def __init__(self, root: Path, ceo="chatgpt"):
        self.memory = _memory(root)
        original = self.memory.read
        self.block_reads = False  # simulates a file that becomes unreadable after the index was built
        self.memory.read = lambda path: self._fail_after_index(path) if self.block_reads else original(path)
        self.saved = {"ceo": ceo}
        self.opened = []
        self.bridge = FlowBridge(FlowContext(
            memory=lambda: self.memory,
            area_levels=lambda: {"Projetos": AreaLevel.FREE, "Estilo": AreaLevel.CONFIRM},
            team=lambda: TEAM,
            saved_ceo=lambda: self.saved["ceo"],
            save_ceo=lambda pid: self.saved.__setitem__("ceo", pid),
            open_app=lambda pid: self.opened.append(pid) or (True, "App oficial aberto."),
        ), _app().clipboard())

    def _fail_after_index(self, path):
        raise OSError("bloqueado")

    @property
    def state(self):
        return self.bridge.state

    def answer(self, text):
        _app().clipboard().setText(text)
        _app().processEvents()

    def send_and_answer(self, text, acknowledge=True):
        self.bridge.approveAndSend(acknowledge)
        assert self.state["waiting"], self.state["error"]
        self.answer(text)


def plan_text(**overrides):
    plan = {"resumo": "Post revisado pelo time.",
            "etapas": [{"id": "e1", "ia": "Gemini", "tarefa": "Analisar", "arquivos": ["Projetos/post.md"]},
                       {"id": "e2", "ia": "Claude", "tarefa": "Revisar", "arquivos": ["Estilo/guia.md"], "usa": ["e1"]}],
            "revisores": ["ChatGPT", "Claude"]}
    plan.update(overrides)
    return "Plano:\n```json\n" + json.dumps(plan, ensure_ascii=False) + "\n```"


def test_start_needs_a_ceo_chosen_by_the_user(tmp_path):
    h = Harness(tmp_path, ceo=None)
    assert h.state["stage"] == "start" and h.state["selectedCeo"] == ""
    assert [o["id"] for o in h.state["ceoOptions"]][:2] == ["chatgpt", "claude"]
    h.bridge.startDemand("Post")
    assert h.state["stage"] == "start" and "CEO" in h.state["error"]
    h.bridge.chooseCeo("claude")
    assert h.saved["ceo"] == "claude" and h.state["selectedCeo"] == "claude"
    h.bridge.chooseCeo("copilot")  # not in the team: ignored
    assert h.saved["ceo"] == "claude"


def test_ceo_request_never_lists_local_only_files(tmp_path):
    h = Harness(tmp_path)
    assert h.state["shareableCount"] == 2
    h.bridge.startDemand("Criar um post")
    package = h.state["package"]
    assert h.state["stage"] == "package" and package["ia"] == "ChatGPT"
    assert "Projetos/post.md" in package["text"] and "Trabalho" not in package["text"]
    assert not package["approved"] and h.opened == []


def test_sensitive_data_blocks_until_acknowledged(tmp_path):
    h = Harness(tmp_path)
    h.bridge.startDemand("Responder fulano@exemplo.com")
    assert h.state["package"]["findings"][0]["kind"] == "e-mail"
    h.bridge.approveAndSend(False)
    assert not h.state["waiting"] and h.state["error"] and h.opened == []
    h.bridge.approveAndSend(True)
    assert h.state["waiting"] and h.opened == ["chatgpt"]
    assert _app().clipboard().text() == h.state["package"]["text"]


def test_full_demand_from_plan_to_consensus(tmp_path):
    h = Harness(tmp_path)
    h.bridge.startDemand("Criar um post")
    h.send_and_answer(plan_text())
    assert h.state["stage"] == "plan"
    plan = h.state["plan"]
    assert plan["pendingConfirmations"] == 1 and not plan["canStart"]
    h.bridge.startExecution()
    assert "confirmação" in h.state["error"]
    h.bridge.confirmFile("e2", "Estilo/guia.md")
    h.bridge.startExecution()
    assert h.state["stage"] == "package" and h.state["package"]["ia"] == "Gemini"
    assert h.state["package"]["files"][0]["level"] == "Livre"
    h.send_and_answer("Análise do Gemini")
    assert "Análise do Gemini" in h.state["package"]["text"]  # step 2 receives step 1
    h.send_and_answer("Texto revisado pelo Claude")
    assert h.state["stage"] == "package" and "rodada 1" in h.state["package"]["title"]
    h.send_and_answer('```json\n{"voto": "aprovar"}\n```')
    h.send_and_answer('```json\n{"voto": "ajustar", "criticas": ["CTA fraco"]}\n```')
    # 1 of 2 approvals is below two thirds: the author gets the critiques for a new version.
    assert h.state["stage"] == "package" and h.state["package"]["title"].startswith("Ajuste")
    assert "CTA fraco" in h.state["package"]["text"]


def test_revision_round_then_consensus_and_readable_board(tmp_path):
    h = Harness(tmp_path)
    h.bridge.startDemand("Criar um post")
    h.send_and_answer(plan_text(revisores=["ChatGPT", "Gemini", "Claude"]))
    h.bridge.confirmFile("e2", "Estilo/guia.md")
    h.bridge.startExecution()
    h.send_and_answer("Análise")
    h.send_and_answer("Versão 1")
    for vote in ('{"voto": "ajustar", "criticas": ["Mais curto"]}',) * 3:
        h.send_and_answer(vote)
    assert h.state["package"]["title"].startswith("Ajuste") and h.state["package"]["ia"] == "Claude"
    h.send_and_answer("Versão 2")
    for vote in ('{"voto": "aprovar"}',) * 3:
        h.send_and_answer(vote)
    final = h.state["final"]
    assert h.state["stage"] == "final" and final["consensus"] and final["rounds"] == 2
    assert final["artifact"] == "Versão 2"
    excerpts = [item["excerpt"] for item in h.state["board"]]
    assert "Post revisado pelo time. (2 etapas)" in excerpts
    assert "Críticas: Mais curto" in excerpts and "{" not in " ".join(excerpts)
    h.bridge.copyFinal()
    assert _app().clipboard().text() == "Versão 2"


def test_bad_plan_offers_correction_and_fresh_request(tmp_path):
    h = Harness(tmp_path)
    h.bridge.startDemand("Criar um post")
    h.send_and_answer("Acho que o Gemini deve começar.")
    assert h.state["stage"] == "package" and h.state["planErrors"]
    assert "correção" in h.state["notice"] and "ÍNDICE" not in h.state["package"]["text"]
    h.bridge.requestFreshPlan()
    assert "ÍNDICE" in h.state["package"]["text"]


def test_manual_answer_when_capture_does_not_happen(tmp_path):
    h = Harness(tmp_path)
    h.bridge.startDemand("Criar um post")
    h.bridge.approveAndSend(True)
    h.bridge.submitManual(plan_text())
    assert h.state["stage"] == "plan"


def test_copy_again_does_not_release_a_new_package(tmp_path):
    h = Harness(tmp_path)
    h.bridge.startDemand("Criar um post")
    h.bridge.approveAndSend(True)
    package_id = h.state["package"]["id"]
    _app().clipboard().setText("")  # the user copied something else meanwhile... nothing captured
    h.bridge.copyAgain()
    assert h.state["waiting"] and h.state["package"]["id"] == package_id
    assert _app().clipboard().text() == h.state["package"]["text"]


def test_unreadable_file_blocks_the_step_until_removed(tmp_path):
    h = Harness(tmp_path)
    h.bridge.startDemand("Criar um post")
    h.send_and_answer(plan_text())
    h.bridge.removeFile("e2", "Estilo/guia.md")
    h.block_reads = True
    h.bridge.startExecution()
    assert h.state["stage"] == "blocked" and h.state["blockedFile"]["path"] == "Projetos/post.md"
    h.bridge.removeBlockedFile()
    assert h.state["stage"] == "package" and h.state["package"]["files"] == []


def _png(color="#7c3aed", size=(300, 200)):
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QColor, QImage
    image = QImage(*size, QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data.data())


def _image_plan():
    return plan_text(resumo="Imagem e legenda",
                     etapas=[{"id": "e1", "ia": "ChatGPT", "tipo": "imagem", "tarefa": "Imagem"},
                             {"id": "e2", "ia": "Claude", "tipo": "entrega", "tarefa": "Legenda", "usa": ["e1"]}],
                     revisores=["Gemini", "Claude"])


def _run_until_caption(h):
    from PySide6.QtGui import QImage
    h.bridge.startDemand("Post com imagem")
    h.send_and_answer(_image_plan())
    h.bridge.startExecution()
    h.bridge.approveAndSend(True)
    _app().clipboard().setImage(QImage.fromData(_png(), "PNG"))  # the user copies the IA's image
    _app().processEvents()
    h.bridge.approveAndSend(True)  # the caption step, which uses the image


def test_image_goes_with_the_next_request_and_into_the_post_preview(tmp_path):
    h = Harness(tmp_path)
    _run_until_caption(h)
    package = h.state["package"]
    assert h.state["waiting"] and package["ia"] == "Claude"
    assert package["images"] == [{"step": "e1", "number": 1, "label": "imagem da etapa 1", "url": "image://pluribus/1/e1"}]
    assert "Copiar imagem" in h.state["instruction"]
    h.bridge.copyAttachedImage("e1")
    assert h.state["waiting"] and "Imagem da etapa 1 copiada" in h.state["notice"]
    assert _app().clipboard().mimeData().hasImage()
    h.answer("Legenda final do post")
    for _ in range(2):
        h.send_and_answer('{"voto": "aprovar"}')
    final = h.state["final"]
    assert h.state["stage"] == "final" and final["artifact"] == "Legenda final do post"
    assert final["imageList"] == [{"step": "e1", "number": 1, "label": "imagem da etapa 1", "url": "image://pluribus/1/e1"}]
    assert final["author"] == "Claude"
    assert any(item["image"] and item["imageUrl"] == "image://pluribus/1/e1" for item in h.state["board"])


def test_images_are_served_only_for_the_current_demand(tmp_path):
    from pluribus.desktop.flow import FlowImageProvider
    from PySide6.QtCore import QSize
    h = Harness(tmp_path)
    _run_until_caption(h)
    provider = FlowImageProvider(h.bridge)
    full = provider.requestImage("1/e1", QSize(), QSize(-1, -1))
    assert (full.width(), full.height()) == (300, 200)
    by_width = provider.requestImage("1/e1", QSize(), QSize(150, 0))  # QML asks by width only
    assert (by_width.width(), by_width.height()) == (150, 100)
    assert provider.requestImage("1/e1", QSize(), QSize(900, 0)).width() == 300  # never scaled up
    assert provider.requestImage("1/e9", QSize(), QSize()).isNull()
    assert provider.requestImage("0/e1", QSize(), QSize()).isNull()  # an older demand
    h.bridge.reset()
    assert provider.requestImage("1/e1", QSize(), QSize()).isNull()


def test_summary_tells_the_home_what_is_happening(tmp_path):
    h = Harness(tmp_path)
    assert h.bridge.summary() == {"active": False, "roles": {"chatgpt": "CEO"}}
    _run_until_caption(h)
    summary = h.bridge.summary()
    assert summary["active"] and summary["status"] == "Aguardando a resposta de Claude."
    assert (summary["done"], summary["total"]) == (1, 2) and not summary["yourTurn"]
    assert summary["roles"] == {"chatgpt": "CEO · Etapa 1", "claude": "Etapa 2", "gemini": "Revisão"}


def _finish(h):
    h.bridge.startDemand("Criar um post")
    h.send_and_answer(plan_text(revisores=["ChatGPT"]))
    h.bridge.confirmFile("e2", "Estilo/guia.md")
    h.bridge.startExecution()
    h.send_and_answer("Análise")
    h.send_and_answer("Post final")
    h.send_and_answer('{"voto": "aprovar"}')
    assert h.state["stage"] == "final"


def test_note_for_the_memory_is_written_only_after_review(tmp_path):
    (tmp_path / "Inbox").mkdir()
    h = Harness(tmp_path)
    h.bridge._context.clock = lambda: __import__("datetime").datetime(2026, 12, 19, 18, 40)
    _finish(h)
    assert h.state["final"]["canSaveNote"] and h.state["final"]["savedNote"] == ""
    h.bridge.prepareNote()
    note = h.state["note"]
    assert h.state["stage"] == "note" and note["path"] == "Inbox/pluribus-2026-12-19-1840-criar-um-post.md"
    assert "## Entrega final\n\nPost final" in note["text"]
    assert list((tmp_path / "Inbox").iterdir()) == []  # nothing written while reviewing
    assert h.bridge.summary()["status"] == "Sua vez: revisar a nota para o cérebro."
    h.bridge.cancelNote()
    assert h.state["stage"] == "final" and list((tmp_path / "Inbox").iterdir()) == []
    h.bridge.prepareNote()
    h.bridge.saveNote("# Minha nota editada", False)
    assert h.state["stage"] == "final" and h.state["final"]["savedNote"] == note["path"]
    assert (tmp_path / note["path"]).read_text(encoding="utf-8") == "# Minha nota editada\n"
    h.bridge.prepareNote()  # one note per demand
    assert h.state["stage"] == "final"


def test_sensitive_edit_needs_acknowledgement_and_keeps_the_text(tmp_path):
    (tmp_path / "Inbox").mkdir()
    h = Harness(tmp_path)
    _finish(h)
    h.bridge.prepareNote()
    h.bridge.saveNote("Ligar para 123.456.789-09", False)
    assert h.state["stage"] == "note" and h.state["error"]
    assert h.state["note"]["text"] == "Ligar para 123.456.789-09" and h.state["note"]["findings"]
    assert list((tmp_path / "Inbox").iterdir()) == []
    h.bridge.saveNote("Ligar para 123.456.789-09", True)
    assert h.state["final"]["savedNote"]


def test_without_an_inbox_the_button_is_not_offered(tmp_path):
    h = Harness(tmp_path)
    _finish(h)
    assert h.state["final"]["canSaveNote"] is False


def _to_discussion(h):
    h.send_and_answer(plan_text())
    h.bridge.confirmFile("e2", "Estilo/guia.md")
    h.bridge.startExecution()
    h.send_and_answer("Análise")
    h.send_and_answer("Post versão 1")
    assert h.state["stage"] == "package" and "rodada 1" in h.state["package"]["title"]


def test_the_user_can_see_and_approve_the_version_under_discussion(tmp_path):
    h = Harness(tmp_path)
    h.bridge.startDemand("Criar um post")
    assert h.state["current"] is None
    _to_discussion(h)
    assert h.state["current"]["artifact"] == "Post versão 1" and h.state["current"]["round"] == 1
    h.send_and_answer('{"voto": "ajustar", "criticas": ["A arte final não existe"]}')
    h.bridge.approveAndSend(True)  # the second reviewer's request is out, waiting
    assert h.state["waiting"]
    h.bridge.closeDiscussion()
    assert h.state["stage"] == "final" and h.state["final"]["closedByUser"] is True
    assert h.state["final"]["consensus"] is False and h.state["final"]["artifact"] == "Post versão 1"
    assert h.state["current"] is None and "encerrada" in h.state["notice"]
    h.answer('{"voto": "aprovar"}')  # a late answer changes nothing
    assert h.state["stage"] == "final" and h.state["final"]["closedByUser"] is True
    assert h.bridge.summary()["status"] == "Entrega pronta para você conferir."
    h.bridge.closeDiscussion()  # nothing to close any more: ignored
    assert h.state["stage"] == "final"


def test_closing_is_offered_only_during_the_discussion(tmp_path):
    h = Harness(tmp_path)
    h.bridge.startDemand("Criar um post")
    h.bridge.closeDiscussion()
    assert h.state["stage"] == "package" and h.state["final"] is None


def test_any_step_can_answer_with_an_image(tmp_path):
    from PySide6.QtGui import QColor, QImage
    h = Harness(tmp_path)
    h.bridge.startDemand("Criar um post")
    h.send_and_answer(plan_text())  # e1 is a "produção" step, not marked as image
    h.bridge.confirmFile("e2", "Estilo/guia.md")
    h.bridge.startExecution()
    assert h.state["package"]["isStep"] and not h.state["package"]["isImage"]
    h.bridge.approveAndSend(True)
    picture = QImage(40, 30, QImage.Format.Format_RGB32)
    picture.fill(QColor("#7c3aed"))
    _app().clipboard().setImage(picture)
    _app().processEvents()
    assert h.state["steps"][0]["done"] and h.state["package"]["ia"] == "Claude"
    assert h.state["package"]["images"] and h.state["board"][0]["image"] is True


def test_use_copied_image_when_it_did_not_arrive_by_itself(tmp_path):
    from PySide6.QtGui import QColor, QImage
    h = Harness(tmp_path)
    h.bridge.startDemand("Criar um post")
    h.send_and_answer(plan_text())
    h.bridge.confirmFile("e2", "Estilo/guia.md")
    h.bridge.startExecution()
    h.bridge.approveAndSend(True)
    h.bridge.useCopiedImage()  # the clipboard holds Pluribus's own request, not an image
    assert h.state["waiting"] and "imagem" in h.state["error"]
    h.bridge.delivery.catcher.cancel()  # simulate the automatic capture missing the copy
    picture = QImage(40, 30, QImage.Format.Format_RGB32)
    picture.fill(QColor("#2563eb"))
    _app().clipboard().setImage(picture)
    _app().processEvents()
    assert h.state["waiting"]
    h.bridge.useCopiedImage()
    assert h.state["steps"][0]["done"] and h.state["package"]["ia"] == "Claude"


def _gemini_image_plan():
    return plan_text(etapas=[{"id": "e1", "ia": "Gemini", "tipo": "imagem", "tarefa": "Arte"},
                             {"id": "e2", "ia": "Claude", "tarefa": "Legenda", "usa": ["e1"]}],
                     revisores=["ChatGPT"])


def _picture(color="#7c3aed"):
    from PySide6.QtGui import QColor, QImage
    picture = QImage(40, 30, QImage.Format.Format_RGB32)
    picture.fill(QColor(color))
    return picture


def test_image_step_waits_for_the_figure_and_ignores_text(tmp_path):
    h = Harness(tmp_path)
    h.bridge.startDemand("Criar um post")
    h.send_and_answer(_gemini_image_plan())
    h.bridge.startExecution()
    h.bridge.approveAndSend(True)
    h.answer("Aqui está a sua imagem! (só texto)")
    assert h.state["waiting"] and "espera a imagem" in h.state["error"]
    assert not h.state["steps"][0]["done"]
    _app().clipboard().setImage(_picture())
    _app().processEvents()
    assert h.state["steps"][0]["done"] and h.state["package"]["ia"] == "Claude"


def test_image_added_at_the_end_goes_to_the_post_and_into_the_note(tmp_path):
    (tmp_path / "Inbox").mkdir()
    h = Harness(tmp_path)
    h.bridge._context.clock = lambda: __import__("datetime").datetime(2026, 12, 19, 18, 40)
    _finish(h)
    assert h.state["final"]["imageList"] == []
    h.bridge.addCopiedImage()  # the clipboard holds text, not an image
    assert "imagem" in h.state["error"] and h.state["final"]["imageList"] == []
    _app().clipboard().setImage(_picture("#2563eb"))
    h.bridge.addCopiedImage()
    images = h.state["final"]["imageList"]
    assert len(images) == 1 and images[0]["label"] == "imagem adicionada por você"
    assert h.bridge.image_bytes(images[0]["url"].removeprefix("image://pluribus/")).startswith(b"\x89PNG")
    h.bridge.prepareNote()
    assert "(pluribus:imagem-1)" in h.state["note"]["text"]
    h.bridge.saveNote(h.state["note"]["text"], False)
    saved = sorted(p.name for p in (tmp_path / "Inbox").iterdir())
    assert saved == ["pluribus-2026-12-19-1840-criar-um-post-imagem-1.png", "pluribus-2026-12-19-1840-criar-um-post.md"]
    assert "1 imagem(ns) ao lado" in h.state["notice"]
    _app().clipboard().clear()


def test_reset_clears_the_session(tmp_path):
    h = Harness(tmp_path)
    h.bridge.startDemand("Criar um post")
    h.bridge.approveAndSend(True)
    h.bridge.reset()
    assert h.state["stage"] == "start" and h.bridge.session is None
    _app().clipboard().setText("resposta tardia")  # the catcher is off: nothing happens
    _app().processEvents()
    assert h.bridge.session is None


# ----- QML ----------------------------------------------------------------------------------------

def _items(item):
    """Every visual descendant (Repeater delegates have no QObject parent, so findChildren misses them)."""
    for child in item.childItems():
        yield child
        yield from _items(child)


def _texts(widget):
    texts = []
    for item in _items(widget.rootObject()):
        value = item.property("text")
        if isinstance(value, str) and value and item.isVisible():
            texts.append(value)
    return texts


@pytest.fixture
def qml_warnings():
    warnings = []

    def handler(mode, context, message):
        if mode in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
            warnings.append(message)
    previous = qInstallMessageHandler(handler)
    yield warnings
    qInstallMessageHandler(previous)


def test_screen_renders_every_stage_without_warnings_or_false_claims(tmp_path, qml_warnings):
    h = Harness(tmp_path)
    widget, errors = create_flow_widget(h.bridge)
    assert widget is not None, errors
    widget.resize(1170, 900)
    widget.show()
    seen = []

    def check(stage):
        _app().processEvents()
        assert h.state["stage"] == stage
        texts = [t for t in _texts(widget) if "<<<" not in t]  # package previews are the IA's text
        joined = " | ".join(texts).casefold()
        assert not any(claim in joined for claim in FORBIDDEN), (stage, joined)
        seen.append(stage)

    check("start")
    h.bridge.startDemand("Criar um post")
    check("package")
    h.bridge.approveAndSend(True)
    check("waiting")
    h.answer(plan_text())
    check("plan")
    h.bridge.confirmFile("e2", "Estilo/guia.md")
    h.bridge.startExecution()
    h.send_and_answer("Análise")
    h.send_and_answer("Versão final")
    h.send_and_answer('{"voto": "aprovar"}')
    h.send_and_answer('{"voto": "aprovar"}')
    check("final")
    assert seen == ["start", "package", "waiting", "plan", "final"]
    assert qml_warnings == []
    widget.close()


def test_screen_controls_are_reachable_by_keyboard(tmp_path):
    h = Harness(tmp_path)
    widget, _ = create_flow_widget(h.bridge)
    _app().processEvents()
    root = widget.rootObject()
    names = {item.objectName(): item for item in _items(root) if item.objectName()}
    assert names["ceo-chatgpt"].property("activeFocusOnTab")
    assert names["ceo-claude"].property("activeFocusOnTab")
    assert not names["startButton"].isEnabled()  # no demand text yet
    widget.close()


# ----- main window: Demandas page and settings -----------------------------------------------------

class _NoLauncher(AppLauncher):
    def __init__(self):
        super().__init__({}, probe=lambda: (), open_shell=lambda t: None, open_url=lambda u: False)


def _window(tmp_path, settings=None):
    from test_home_qml import _service  # reuse the synthetic discovery
    store = InMemorySettingsStore(settings or UserSettings())
    window = MainWindow(_memory(tmp_path), _service(), settings_store=store, app_launcher=_NoLauncher())
    return window, store


def test_demandas_page_is_in_both_menus(tmp_path):
    window, _ = _window(tmp_path)
    assert window.flow_page is not None and window.flow_load_errors == ()
    window.show()
    window.nav_buttons["flow"].click()
    assert window.flow_page.isVisible() and window.nav_panel.isVisible()
    window.close()


def test_settings_save_ceo_and_area_levels(tmp_path):
    window, store = _window(tmp_path)
    combo = window.ceo_combo
    assert combo.itemText(0) == "Escolha o CEO" and combo.currentIndex() == 0
    assert combo.itemText(1) == "ChatGPT (sugerido)" and combo.itemText(2) == "Claude (sugerido)"
    window._on_ceo_combo(2)
    assert store.load().settings.ceo_platform == "claude"
    assert window.flow_bridge.state["selectedCeo"] == "claude"
    assert set(window.area_level_combos) == {"Estilo", "Projetos", "Trabalho"}
    for combo in window.area_level_combos.values():  # fail-closed default
        assert combo.currentData() == "local_only"
    assert window.flow_bridge.state["shareableCount"] == 0
    window._set_area_level("Projetos", "free")
    assert dict(store.load().settings.area_levels) == {"Projetos": "free"}
    assert window.flow_bridge.state["shareableCount"] == 1
    window.close()


def test_saved_choices_come_back(tmp_path):
    window, _ = _window(tmp_path, UserSettings(ceo_platform="chatgpt", area_levels={"Estilo": "confirm"}))
    assert window.ceo_combo.currentData() == "chatgpt"
    assert window.area_level_combos["Estilo"].currentData() == "confirm"
    window.close()
