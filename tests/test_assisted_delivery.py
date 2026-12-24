import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QByteArray, QIODevice  # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication, QImage  # noqa: E402

from pluribus.desktop.assisted import (  # noqa: E402
    AssistedDelivery, CLOUD_FORMAT, HISTORY_FORMAT, OWN_FORMAT, ResponseCatcher, copy_protected_image,
    instruction, protected_mime,
)
from pluribus.desktop.launcher import (  # noqa: E402
    AppLauncher, StartEntry, TrustedApp, decide, parse_probe, probe_script,
)
from pluribus.orchestration import (  # noqa: E402
    AreaLevel, BrainEntry, BrainIndex, DemandSession, Phase, SessionError,
)
from pluribus.orchestration.session import IMAGE_PLACEHOLDER  # noqa: E402

TEAM = {"chatgpt": "ChatGPT", "gemini": "Gemini", "claude": "Claude", "muse": "Muse"}
INDEX = BrainIndex((BrainEntry("Projetos/post.md", "Projetos", "Ideia", AreaLevel.FREE),))


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication   # other test files need widgets in the same process
    return QApplication.instance() or QApplication([])


def png_bytes() -> bytes:
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(QColor("#7c3aed"))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data.data())


# ----- launcher: only confirmed official apps are opened --------------------------------------

REAL_ENTRIES = (
    StartEntry("OpenAI.Codex_2p2nqsd0c76g0!App", "ChatGPT.exe", True, signature_kind="Store"),
    StartEntry("Claude_pzs8sxrjxfjjc!Claude", "Claude.exe", True, signature_kind="Developer"),
    StartEntry("Facebook.Muse_8xx8rvfyw5nnt!App", "Muse.Root.exe", True, signature_kind="Store"),
    StartEntry("com.google.gemini.windows", "Gemini.exe", False, signature_status="Valid", signer_org="Google LLC"),
)


def test_confirmed_apps_open_as_desktop():
    for platform_id in TEAM:
        assert decide(platform_id, REAL_ENTRIES).desktop


@pytest.mark.parametrize("entry", [
    StartEntry("MuseAI_0000000000000!App", "Muse.Root.exe", True, signature_kind="Store"),       # look-alike
    StartEntry("Facebook.Muse_8xx8rvfyw5nnt!App", "Other.exe", True, signature_kind="Store"),   # wrong exe
    StartEntry("Facebook.Muse_8xx8rvfyw5nnt!App", "Muse.Root.exe", True, signature_kind="None"),
])
def test_look_alike_or_unsigned_packages_fall_back_to_web(entry):
    assert not decide("muse", (entry,)).desktop


@pytest.mark.parametrize("entry", [
    StartEntry("com.google.gemini.windows", "Gemini.exe", False, signature_status="NotSigned"),
    StartEntry("com.google.gemini.windows", "Gemini.exe", False, signature_status="Valid", signer_org="Outra"),
    StartEntry("com.google.gemini.windows", "Gemini.exe", True, signature_kind="Store"),
])
def test_unpackaged_app_needs_valid_signature_from_expected_org(entry):
    assert not decide("gemini", (entry,)).desktop


def test_two_candidates_are_ambiguous_and_fall_back_to_web():
    extra = StartEntry("OpenAI.Other_2p2nqsd0c76g0!App", "ChatGPT.exe", True, signature_kind="Store")
    decision = decide("chatgpt", REAL_ENTRIES + (extra,))
    assert not decision.desktop and "segurança" in decision.reason


def test_probe_output_parsing_is_defensive():
    one = json.dumps({"aumid": "a!b", "executable": "x.exe", "packaged": True})
    assert len(parse_probe(one)) == 1
    assert parse_probe("not json") == () and parse_probe("[{\"aumid\": 1}]") == ()
    assert parse_probe('[{"aumid": "a", "executable": "x", "packaged": "yes"}]')[0].packaged is False


def test_probe_script_only_mentions_trusted_identities():
    script = probe_script((TrustedApp("x", "x.exe", publisher_hash="h'1"),))
    assert "'h''1'" in script and "Get-AuthenticodeSignature" in script


def test_launcher_opens_desktop_or_falls_back_to_web():
    shell, urls = [], []
    launcher = AppLauncher({"chatgpt": "https://chatgpt.com/", "copilot": "http://inseguro"},
                           probe=lambda: REAL_ENTRIES, open_shell=shell.append,
                           open_url=lambda url: urls.append(url) or True)
    assert launcher.open("chatgpt") == (True, "App oficial aberto.")
    assert shell == ["shell:AppsFolder\\OpenAI.Codex_2p2nqsd0c76g0!App"]
    assert launcher.open("copilot")[0] is False and urls == []  # non-https never opened

    def broken(target):
        raise OSError("falhou")
    fallback = AppLauncher({"claude": "https://claude.ai/"}, probe=lambda: REAL_ENTRIES, open_shell=broken,
                           open_url=lambda url: urls.append(url) or True)
    opened, message = fallback.open("claude")
    assert opened and urls == ["https://claude.ai/"] and "web" in message


def test_probe_runs_once_per_launcher_when_it_confirms_apps():
    calls = []
    launcher = AppLauncher({}, probe=lambda: calls.append(1) or REAL_ENTRIES, open_shell=lambda t: None,
                           open_url=lambda u: False)
    launcher.decision("chatgpt")
    launcher.decision("claude")
    assert calls == [1]


def test_a_probe_that_found_nothing_is_tried_again():
    results = [(), REAL_ENTRIES]  # e.g. the first run timed out
    launcher = AppLauncher({}, probe=lambda: results.pop(0), open_shell=lambda t: None, open_url=lambda u: False)
    assert not launcher.decision("chatgpt").desktop
    assert launcher.decision("chatgpt").desktop


def test_prefetch_runs_in_the_background_and_failures_mean_web():
    import threading
    started = threading.Event()

    def probe():
        started.set()
        return REAL_ENTRIES
    launcher = AppLauncher({}, probe=probe, open_shell=lambda t: None, open_url=lambda u: False)
    launcher.prefetch()
    assert started.wait(5)
    assert launcher.decision("muse").desktop

    def broken():
        raise RuntimeError("falhou")
    failing = AppLauncher({}, probe=broken, open_shell=lambda t: None, open_url=lambda u: False)
    failing.prefetch()
    assert not failing.decision("muse").desktop


def test_chatgpt_is_the_app_entry_not_the_other_entry_of_the_same_package():
    skydive = StartEntry("OpenAI.Codex_2p2nqsd0c76g0!Skydive", "ChatGPT.exe", True, signature_kind="Store")
    assert decide("chatgpt", REAL_ENTRIES + (skydive,)).aumid == "OpenAI.Codex_2p2nqsd0c76g0!App"
    assert not decide("chatgpt", (skydive,)).desktop


# ----- clipboard ---------------------------------------------------------------------------------

def test_protected_copy_carries_the_windows_opt_out_formats(app):
    mime = protected_mime("pedido")
    assert mime.text() == "pedido"
    for name in (HISTORY_FORMAT, CLOUD_FORMAT):
        assert bytes(mime.data(f'application/x-qt-windows-mime;value="{name}"').data()) == b"\x00\x00\x00\x00"


def test_catcher_ignores_own_copy_and_reads_nothing_when_disarmed(app):
    clipboard = app.clipboard()
    catcher = ResponseCatcher(clipboard)
    captured = []
    catcher.captured.connect(captured.append)
    clipboard.setText("antes de armar")
    catcher.arm("p1", "o pedido")
    clipboard.setText("o pedido")
    clipboard.setText("")
    assert captured == [] and catcher.armed
    clipboard.setText("a resposta")
    app.processEvents()
    assert [(c.package_id, c.text) for c in captured] == [("p1", "a resposta")]
    assert not catcher.armed
    clipboard.setText("depois")
    app.processEvents()
    assert len(captured) == 1


def test_catcher_takes_images_only_when_asked(app):
    clipboard = app.clipboard()
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(QColor("#2563eb"))
    catcher = ResponseCatcher(clipboard)
    captured = []
    catcher.captured.connect(captured.append)
    catcher.arm("p1", "pedido", accept_image=False)
    clipboard.setImage(image)
    app.processEvents()
    assert captured == []
    catcher.cancel()
    catcher.arm("p2", "pedido", accept_image=True)
    clipboard.setImage(image)
    app.processEvents()
    assert captured and captured[0].image_png.startswith(b"\x89PNG")


# ----- the whole assisted loop -------------------------------------------------------------------

def plan_answer(kind="producao"):
    return "```json\n" + json.dumps({
        "etapas": [{"id": "e1", "ia": "Gemini", "tipo": kind, "tarefa": "Fazer", "arquivos": ["Projetos/post.md"]}],
        "revisores": ["claude"],
    }) + "\n```"


def test_deliver_refuses_unapproved_packages(app):
    session = DemandSession("Post", TEAM, "chatgpt", INDEX, lambda path: "conteúdo")
    delivery = AssistedDelivery(session, app.clipboard(), lambda pid: (True, "App oficial aberto."))
    package = session.request_plan()
    with pytest.raises(SessionError):
        delivery.deliver(package.package_id)
    assert not delivery.catcher.armed


def test_assisted_loop_from_plan_to_consensus(app):
    clipboard = app.clipboard()
    opened = []
    session = DemandSession("Post", TEAM, "chatgpt", INDEX, lambda path: "conteúdo")
    delivery = AssistedDelivery(session, clipboard, lambda pid: opened.append(pid) or (True, "App oficial aberto."))
    results = []
    delivery.answered.connect(lambda answer, result: results.append(answer.package_id))

    def run(package, answer):
        session.approve(package.package_id)
        message = delivery.deliver(package.package_id)
        assert clipboard.text() == package.text and "Cole com Ctrl+V" in message and "envie" in message
        clipboard.setText(answer)
        app.processEvents()

    run(session.request_plan(), plan_answer())
    assert session.phase is Phase.PLAN_REVIEW
    session.start_execution()
    run(session.step_package("e1"), "Texto do Gemini")
    assert session.phase is Phase.DISCUSSION
    (review,) = session.review_packages()
    run(review, '```json\n{"voto": "aprovar"}\n```')
    assert session.phase is Phase.DONE and session.final().artifact == "Texto do Gemini"
    assert opened == ["chatgpt", "gemini", "claude"] and len(results) == 3


def test_image_step_is_captured_and_reaches_the_final_delivery(app):
    clipboard = app.clipboard()
    session = DemandSession("Imagem", TEAM, "chatgpt", INDEX, lambda path: "conteúdo")
    delivery = AssistedDelivery(session, clipboard, lambda pid: (False, "Não foi possível abrir esta IA."))
    plan = session.request_plan()
    session.approve(plan.package_id)
    delivery.deliver(plan.package_id)
    clipboard.setText(plan_answer("imagem"))
    app.processEvents()
    session.start_execution()
    step = session.step_package("e1")
    session.approve(step.package_id)
    message = delivery.deliver(step.package_id)
    assert "Copiar imagem" in message and "manualmente" in message
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(QColor("#7c3aed"))
    clipboard.setImage(image)
    app.processEvents()
    assert session.step_result("e1") == IMAGE_PLACEHOLDER
    (review,) = session.review_packages()
    session.approve(review.package_id)
    delivery.deliver(review.package_id)
    clipboard.setText('{"voto": "aprovar"}')
    app.processEvents()
    final = session.final()
    assert final.images and final.images[0][0] == "e1" and final.images[0][1].startswith(b"\x89PNG")


def test_failed_submission_is_reported_not_raised(app):
    clipboard = app.clipboard()
    session = DemandSession("Post", TEAM, "chatgpt", INDEX, lambda path: "conteúdo")
    delivery = AssistedDelivery(session, clipboard, lambda pid: (True, "App oficial aberto."))
    failures = []
    delivery.failed.connect(lambda pid, message: failures.append(message))
    plan = session.request_plan()
    session.approve(plan.package_id)
    delivery.deliver(plan.package_id)
    session.change_ceo("claude")  # closes the open request while the catcher still waits
    clipboard.setText("resposta tardia")
    app.processEvents()
    assert failures and session.phase is Phase.PLANNING


def test_session_validates_images():
    session = DemandSession("Post", TEAM, "chatgpt", INDEX, lambda path: "conteúdo")
    plan = session.request_plan()
    session.approve(plan.package_id)
    session.release(plan.package_id)
    session.submit_plan(plan.package_id, plan_answer("imagem"))
    session.start_execution()
    step = session.step_package("e1")
    session.approve(step.package_id)
    session.release(step.package_id)
    with pytest.raises(ValueError):
        session.submit_step(step.package_id, "", b"GIF89a")
    with pytest.raises(ValueError):
        session.submit_step(step.package_id, "")
    session.submit_step(step.package_id, "legenda", png_bytes())
    assert session.step_result("e1") == "legenda"


# ----- 0.6e: images go along with the requests that need them -----------------------------------

def image_then_text_plan():
    return "```json\n" + json.dumps({
        "etapas": [{"id": "e1", "ia": "ChatGPT", "tipo": "imagem", "tarefa": "Imagem"},
                   {"id": "e2", "ia": "Claude", "tipo": "entrega", "tarefa": "Legenda", "usa": ["e1"]},
                   {"id": "e3", "ia": "Gemini", "tarefa": "Outra coisa", "arquivos": ["Projetos/post.md"]}],
        "revisores": ["claude", "gemini"], "etapa_final": "e2",
    }) + "\n```"


def _session_after_image():
    session = DemandSession("Post", TEAM, "chatgpt", INDEX, lambda path: "conteúdo")
    plan = session.request_plan()
    session.approve(plan.package_id)
    session.release(plan.package_id)
    session.submit_plan(plan.package_id, image_then_text_plan())
    session.start_execution()
    step = session.step_package("e1")
    session.approve(step.package_id)
    session.release(step.package_id)
    session.submit_step(step.package_id, "", png_bytes())
    return session


def test_steps_and_reviews_that_need_the_image_carry_it():
    session = _session_after_image()
    caption = session.step_package("e2")
    other = session.step_package("e3")
    assert caption.images == ("e1",) and "IMAGEM ANEXA" in caption.text and "e1" in caption.text
    assert other.images == () and "IMAGEM ANEXA" not in other.text  # does not use e1
    assert session.image("e1").startswith(b"\x89PNG")
    with pytest.raises(SessionError):
        session.image("e3")
    for package, answer in ((caption, "Legenda"), (other, "Outra")):
        session.approve(package.package_id)
        session.release(package.package_id)
        session.submit_step(package.package_id, answer)
    reviews = session.review_packages()
    assert reviews and all(review.images == ("e1",) and "IMAGEM ANEXA" in review.text for review in reviews)


def test_attached_image_is_copied_only_while_its_package_waits(app):
    clipboard = app.clipboard()
    session = _session_after_image()
    delivery = AssistedDelivery(session, clipboard, lambda pid: (True, "App oficial aberto."))
    caption = session.step_package("e2")
    assert delivery.copy_attached_image(caption.package_id, "e1") is False  # not released yet
    session.approve(caption.package_id)
    message = delivery.deliver(caption.package_id)
    assert "Copiar imagem" in message and "mesma mensagem" in message
    assert delivery.copy_attached_image(caption.package_id, "e3") is False  # not attached
    assert delivery.copy_attached_image(caption.package_id, "e1") is True
    app.processEvents()
    mime = clipboard.mimeData()
    assert mime.hasImage() and mime.hasFormat(OWN_FORMAT)
    assert delivery.catcher.armed  # Pluribus's own copy is never taken as the answer
    clipboard.setText("Legenda pronta")
    app.processEvents()
    assert session.step_result("e2") == "Legenda pronta"


def test_catcher_ignores_anything_pluribus_copied(app):
    clipboard = app.clipboard()
    catcher = ResponseCatcher(clipboard)
    captured = []
    catcher.captured.connect(captured.append)
    catcher.arm("p1", "o pedido", accept_image=True)
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(QColor("#7c3aed"))
    copy_protected_image(clipboard, image)
    clipboard.setMimeData(protected_mime("outro texto do próprio Pluribus"))
    app.processEvents()
    assert captured == [] and catcher.armed
    catcher.cancel()


def test_instruction_never_claims_sending():
    session = DemandSession("Post", TEAM, "chatgpt", INDEX, lambda path: "conteúdo")
    text = instruction(session.request_plan(), "ChatGPT")
    assert "(CEO)" in text and "enviad" not in text.casefold()
