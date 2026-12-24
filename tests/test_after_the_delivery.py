"""1.0: images drawn by Gemini, images taken from Downloads, and what the user does with a delivery."""
import json
import os
import re
import sys
import time

import pytest
from PySide6.QtTest import QTest

from pluribus.desktop import conversations
from pluribus.desktop.downloads import DownloadWatch, latest
from pluribus.orchestration.session import SessionError
from tests.fakes_ai import ADJUST, APPROVE, app, delivery, plan, pump
from tests.test_automatic_demands import Bench, commands
from tests.test_images_and_pages import PNG, _drawing, _plan


# ----- Agy draws: a real program that behaves like it -----

FAKE_AGY = r'''
import json, os, sys, time
from pathlib import Path
home, mode = Path(os.environ["FAKE_HOME"]) / ".gemini" / "antigravity-cli" / "brain", sys.argv[1]
prompt = json.loads(sys.stdin.readline())["message"]["content"]
def say(event): print(json.dumps(event), flush=True)
say({"event": "init", "init": {"cwd": os.getcwd()}})
(home / "conv-1" / ".tempmediaStorage").mkdir(parents=True, exist_ok=True)
made = home / ("conv-1" if mode != "child" else "conv-filha") / "cafeteria.png"
made.parent.mkdir(parents=True, exist_ok=True)
png = bytes.fromhex(os.environ["PNG"])
if mode != "nothing":
    made.write_bytes(png)
    (home / "conv-1" / ".tempmediaStorage" / "rascunho.png").write_bytes(b"\x89PNG rascunho")
say({"event": "result", "result": {"conversation_id": "conv-1", "status": "SUCCESS" if mode != "late" else "ERROR",
     "error": "timed out", "response": str(made) if mode != "nothing" else "Limite de imagens atingido", "usage": {"input_tokens": 9, "output_tokens": 3}}})
sys.exit(3 if mode == "late" else 0)
'''


@pytest.mark.parametrize("mode, works", [("normal", True), ("child", True), ("late", True), ("nothing", False)])
def test_the_picture_agy_saved_is_found(tmp_path, monkeypatch, mode, works):
    app()
    from dataclasses import replace
    monkeypatch.setattr(conversations.Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setenv("FAKE_HOME", str(tmp_path))
    monkeypatch.setenv("PNG", PNG.hex())
    old = tmp_path / ".gemini/antigravity-cli/brain/antiga/velha.png"
    old.parent.mkdir(parents=True)
    old.write_bytes(PNG)
    os.utime(old, (1, 1))
    runner = replace(conversations.AGY_DRAW, arguments=("-c", FAKE_AGY, mode))
    turn = conversations.TurnProcess(runner, sys.executable, "uma cafeteria")
    images, answers = [], []
    turn.drawn.connect(lambda png: images.append(bytes(png)))
    turn.done.connect(lambda answer, problem: answers.append((answer, problem)))
    turn.start()
    end = time.monotonic() + 15
    while not answers and time.monotonic() < end:
        QTest.qWait(20)
    if works:
        assert len(images) == 1 and images[0].startswith(b"\x89PNG") and answers == [("pronto", "")]
    else:
        assert images == [] and "Limite de imagens atingido" in answers[0][1]        # and never the old picture


def test_agy_draws_with_everything_else_closed():
    rules = json.loads(conversations.AGY_DRAW.arguments[-1])["permissions"]
    assert {"command(*)", "read_url(*)", "mcp(*)"} <= set(rules["deny"]) and rules["allow"] == []
    assert set(rules["ask"]) == {"read_file(*)", "write_file(*)"} and "--sandbox" in conversations.AGY_DRAW.arguments
    assert conversations.AGY_DRAW.input("x") == next(r for r in conversations.RUNNERS if r.command == "agy").input("x")


def test_a_path_outside_its_folder_is_not_opened(tmp_path, monkeypatch):
    monkeypatch.setattr(conversations.Path, "home", staticmethod(lambda: tmp_path))
    (tmp_path / "fotos").mkdir()
    (tmp_path / "fotos" / "minha.png").write_bytes(PNG)
    said = json.dumps({"event": "result", "result": {"response": str(tmp_path / "fotos" / "minha.png")}}).encode()
    assert conversations._drawn_image("agy", said, tmp_path / "nada", 0) is None


def test_the_terminals_choose_who_draws(tmp_path):
    from tests.test_window_v1 import Bench as Window
    b = Window(tmp_path)
    talk = b.window.team_talk
    b.ai.answer = lambda command, prompt: PNG
    assert talk.handle("talk_image", {"text": "um trigal", "from": "claude"})["ok"]
    assert talk.handle("talk_image", {"text": "um trigal", "from": "claude", "to": "agy"})["ok"]
    pump()
    assert [command for command, _ in b.ai.asked] == ["codex", "agy"] and all(runner.draws for runner in b.ai.runners)
    assert "não gera imagens" in talk.handle("talk_image", {"text": "x", "to": "claude"})["error"]
    b.window.close()


# ----- Downloads -----

def test_a_new_picture_in_downloads_is_noticed_once_it_is_whole(tmp_path):
    app()
    (tmp_path / "antiga.png").write_bytes(PNG)
    watch, seen = DownloadWatch(lambda: tmp_path), []
    watch.arrived.connect(seen.append)
    watch.arm()
    new = tmp_path / "nova.png"
    for size in (10, 40):
        new.write_bytes(PNG[:size])
        watch.look()
    (tmp_path / "leia.txt").write_text("x")
    assert seen == []
    watch.look()
    watch.look()
    assert seen == [str(new)] and latest(tmp_path) in (new, tmp_path / "antiga.png") and latest(tmp_path / "nada") is None
    watch.cancel()
    assert not watch.armed


def _waiting(tmp_path):
    folder = tmp_path / "Downloads"
    folder.mkdir()
    bench = Bench(tmp_path, _drawing([_plan()], "limite"))
    bench.bridge._context.downloads = lambda: folder
    bench.bridge._watch._folder = lambda: folder
    bench.run("Uma página com imagem")
    assert not bench.bridge._watch.armed                    # looks only while an image is awaited
    bench.bridge.approveAndSend(False)
    assert bench.bridge._watch.armed and bench.s["isImage"]
    return bench, folder


def _look(bench):
    bench.bridge._watch.look()
    bench.bridge._watch.look()
    pump(200)


def test_the_downloaded_image_of_an_ia_goes_in_by_itself(tmp_path):
    bench, folder = _waiting(tmp_path)
    (folder / "Gemini_Generated_Image_abc.png").write_bytes(PNG)
    _look(bench)
    assert bench.s["stage"] == "final" and bench.s["final"]["images"] == 1 and not bench.bridge._watch.armed
    assert (folder / "Gemini_Generated_Image_abc.png").exists()


def test_another_picture_waits_for_a_click(tmp_path):
    bench, folder = _waiting(tmp_path)
    (folder / "recibo.png").write_bytes(PNG)
    _look(bench)
    assert bench.s["stage"] == "waiting" and bench.s["downloaded"] == "recibo.png"
    bench.bridge.useDownloaded()
    pump(200)
    assert bench.s["stage"] == "final" and bench.s["final"]["images"] == 1


def test_a_copy_that_did_not_arrive_is_explained(tmp_path):
    bench, _ = _waiting(tmp_path)                           # the clipboard still has the request
    bench.bridge.useCopiedImage()
    assert "A cópia não chegou aqui" in bench.s["error"] and "Downloads" in bench.s["error"]


# ----- after the delivery -----

def _undecided(tmp_path, votes=(ADJUST, ADJUST)):
    """A demand that ends without consensus, and then what the test puts in `later`."""
    votes, later = iter(votes), []

    def answer(command, prompt):
        if "Você é o CEO" in prompt:
            return plan([("e1", "claude", "Escreva", [], [])], ["chatgpt"])
        if "Rodada de discussão" in prompt:
            return next(votes, APPROVE)
        return delivery(later.pop(0) if later else "Versão do time")
    bench = Bench(tmp_path, answer)
    bench.run("um post")
    return bench, later


def test_without_consensus_what_is_open_is_shown_and_the_team_goes_on(tmp_path):
    bench, later = _undecided(tmp_path)
    final = bench.s["final"]
    assert not final["consensus"] and final["open"] == [{"ia": "ChatGPT", "text": "curto ampliar"}]
    later.append("Versão ampliada")
    bench.bridge.reopenDiscussion("")                       # nothing written: the author fixes what was open
    pump(200)
    assert bench.s["stage"] == "final" and bench.s["final"]["consensus"] and bench.s["final"]["artifact"] == "Versão ampliada"
    assert bench.s["final"]["open"] == []


def test_the_user_asks_for_a_change_and_the_reviewers_know(tmp_path):
    bench, later = _undecided(tmp_path, votes=(APPROVE,))
    assert bench.s["final"]["consensus"]
    bench.bridge.reopenDiscussion("   ")
    assert "Escreva o que precisa mudar" in bench.s["error"] and bench.s["stage"] == "final"
    asked = len(bench.ai.asked)
    later.append("Título curto")
    bench.bridge.reopenDiscussion("deixe o título curto")
    pump(200)
    author, review = bench.ai.asked[asked:]
    assert author[0] == "claude" and "deixe o título curto" in author[1] and "vale mais" in author[1]
    assert review[0] == "codex" and "deixe o título curto" in review[1]
    assert bench.s["final"]["artifact"] == "Título curto" and bench.s["final"]["consensus"]
    assert any(said["mine"] and said["text"] == "deixe o título curto" for said in bench.bridge.team_messages())


def test_the_user_edits_and_the_team_judges_that_version(tmp_path):
    bench, _ = _undecided(tmp_path)
    assert bench.bridge.finalText() == "Versão do time"
    bench.bridge.editFinal("  ")
    assert "vazia" in bench.s["error"] and not bench.s["final"]["edited"]
    bench.bridge.editFinal("A minha versão")
    assert bench.s["final"]["artifact"] == "A minha versão" and bench.s["final"]["edited"]
    other = bench.new_bridge()                              # it survives closing the app
    other.openDemand(bench.bridge.demand_id)
    assert other.state["final"]["edited"] and other.finalText() == "A minha versão"
    other.close()
    asked = len(bench.ai.asked)
    bench.bridge.reopenDiscussion("")
    pump(200)
    assert [command for command, _ in bench.ai.asked[asked:]] == ["codex"] and "A minha versão" in bench.ai.asked[-1][1]
    assert bench.s["final"]["consensus"] and bench.s["final"]["artifact"] == "A minha versão"


def test_sensitive_data_in_what_the_user_asks_stops_before_leaving(tmp_path):
    bench, _ = _undecided(tmp_path)
    asked = len(bench.ai.asked)
    bench.bridge.reopenDiscussion("inclua o CPF 529.982.247-25")
    pump(100)
    assert len(bench.ai.asked) == asked and bench.s["stage"] == "package" and bench.s["package"]["findings"]


def test_the_image_of_the_delivery_can_be_made_again_swapped_and_taken_out(tmp_path):
    bench = Bench(tmp_path, _drawing([_plan()]))
    bench.run("Uma página com imagem")
    before = bench.s["final"]["imageList"][0]["url"]
    from tests.test_images_and_pages import _copy_image
    bench.bridge.redrawImage("gemini", "céu mais claro")
    assert bench.s["final"]["drawing"]
    pump(100)
    assert not bench.s["final"]["drawing"] and "céu mais claro" in bench.ai.asked[-1][1] and "bairro" in bench.ai.asked[-1][1]
    assert bench.s["final"]["images"] == 1 and bench.s["final"]["imageList"][0]["url"] != before      # not the cached one
    _copy_image()
    bench.bridge.swapForCopied(0)
    swapped = bench.bridge.session.final().images[0][1]
    assert swapped != PNG and bench.s["final"]["images"] == 1
    other = bench.new_bridge()
    other.openDemand(bench.bridge.demand_id)
    assert other.session.final().images[0][1] == swapped    # the file on disk was replaced too
    other.close()
    bench.ai.answer = lambda *_: (_ for _ in ()).throw(RuntimeError("limite"))
    bench.bridge.redrawImage("chatgpt", "")
    pump(100)
    assert "A anterior continua" in bench.s["error"] and bench.bridge.session.final().images[0][1] == swapped
    bench.bridge.dropImage(0)
    assert bench.s["final"]["images"] == 0 and bench.s["final"]["artifact"]


def test_nothing_changes_before_the_end(tmp_path):
    bench = Bench(tmp_path, _drawing([_plan()]))
    bench.ai.hold = True
    bench.bridge.startAutomatic("Uma página")
    for act in (lambda s: s.edit("x"), lambda s: s.reopen("x"), lambda s: s.drop_image("e1")):
        with pytest.raises(SessionError):
            act(bench.bridge.session)
    bench.bridge.close()


def test_the_buttons_of_the_delivery(tmp_path):
    from tests.test_window_v1 import Bench as Window
    b = Window(tmp_path)
    w = b.window
    b.ai.answer = _drawing([_plan(), _plan()])
    w._start_demand("uma página com imagem")
    pump(200)
    w.show_page("flow")
    pump()
    b.click(w.flow_page, "editFinalButton")
    box = b.item(w.flow_page, "editBox")
    assert box.property("text") == w.flow_bridge.finalText()
    box.setProperty("text", "Só um texto")
    b.click(w.flow_page, "saveEditButton")
    assert w.flow_bridge.state["final"]["edited"] and w.flow_bridge.state["final"]["artifact"] == "Só um texto"
    b.click(w.flow_page, "discussButton")
    b.click(w.flow_page, "redraw-gemini")
    pump(100)
    assert [command for command, _ in b.ai.asked][-1] == "agy" and not w.flow_bridge.state["error"]
    b.click(w.flow_page, "discussButton")
    b.item(w.flow_page, "wishBox").setProperty("text", "mais curto")
    b.click(w.flow_page, "reopenButton")
    pump(200)
    assert w.flow_bridge.state["stage"] == "final" and any("mais curto" in prompt for _, prompt in b.ai.asked)
    assert re.search("mais curto", b.ai.asked[-1][1])
    w.close()


def test_an_undo_that_is_not_possible_is_told(tmp_path):
    from tests.test_window_v1 import Bench as Window
    b = Window(tmp_path)
    b.window._undo_brain("nao-existe")
    assert b.window.toast.label.text()
    b.window.keeper().memory.root.rename(tmp_path / "sumiu")
    b.window._backup_now()
    assert b.window.toast.label.text()
    b.window.close()


def test_a_request_written_for_an_app_is_written_again_when_the_team_goes_on_alone(tmp_path):
    bench = Bench(tmp_path, _drawing([_plan().replace('["chatgpt"]', '["gemini"]')]))
    bench.ai.hold = True
    bench.bridge.startAutomatic("Uma página com imagem")
    for _ in range(3):                                      # plan, image, page
        pump(5)
        bench.ai.turns[-1].finish()
    pump(5)
    bench.bridge.continueAssisted()
    bench.bridge.requestFreshPlan()                         # does nothing here
    bench.bridge.addCopiedImage()
    bench.bridge.session.prepare_again(bench.bridge._current_id)
    bench.bridge._advance()
    assert bench.bridge.session.package(bench.bridge._current_id).images      # Gemini would get them in its app
    bench.ai.hold = False
    bench.bridge.resumeAutomatic()
    pump(200)
    assert bench.s["stage"] == "final" and commands(bench)[-1] == "agy"
