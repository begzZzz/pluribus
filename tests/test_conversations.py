"""0.8: two IAs talking, with a stop for the user. No real IA runs here."""
import json
import os
import sys

import pytest
from PySide6.QtCore import QObject, Signal

from pluribus.advanced.conversation import Conversation, ConversationError, Pause, State, split_result
from pluribus.advanced.workspace import BlockKind, InMemoryWorkspaceStore, Workspace, WorkspaceError
from pluribus.desktop import conversations as conv
from pluribus.desktop.canvas import CanvasBridge
from tests.test_terminals import FakeSpawn, _app, _find, _manager, _screen


def _talk(step=4):
    return Conversation.start("Escrevam um texto", ("Claude", "Codex"), step)


# ----- the rules ----------------------------------------------------------------------------------

def test_they_take_turns_and_stop_at_the_limit():
    c = _talk(3)
    for text in ("um", "dois"):
        c = c.record(text)
        assert c.state is State.RUNNING
    c = c.record("três")
    assert [m.speaker for m in c.messages] == ["Claude", "Codex", "Claude"]
    assert (c.state, c.pause) == (State.REVIEW, Pause.LIMIT)
    with pytest.raises(ConversationError):
        c.record("quatro")
    c = c.resume(2, "mais curto")
    assert c.next_speaker == "Codex" and c.allowance == 5 and c.count == 3
    assert "USUÁRIO (orientação nova)" in c.prompt() and "mais curto" in c.prompt()
    assert c.record("a").record("b").state is State.REVIEW


def test_agreement_needs_a_proposal_of_the_other_just_before():
    assert _talk().record("DE ACORDO").state is State.RUNNING
    proposed = _talk().record("Pronto.\n**RESULTADO FINAL:**\nO texto")
    assert proposed.result == "O texto" and proposed.state is State.RUNNING
    done = proposed.record("**DE ACORDO.**\nBom.")
    assert done.state is State.FINISHED and done.agreed and done.result == "O texto"
    same = proposed.record("DE ACORDO\n\nRESULTADO FINAL\n\nO  texto\n")   # agrees and repeats it
    assert same.agreed and same.state is State.FINISHED
    assert not proposed.record("Não estou DE ACORDO").agreed
    changed = proposed.record("DE ACORDO\nRESULTADO FINAL\nOutro texto")   # a new version is not agreement
    assert not changed.agreed and changed.result == "Outro texto"
    assert not proposed.record("Falta algo").record("DE ACORDO").agreed
    guided = proposed.interrupt(Pause.STOPPED).resume(4, "mude o título")
    assert not guided.record("DE ACORDO").agreed                            # the user asked for a change since
    assert split_result("o RESULTADO FINAL vem depois") is None and split_result("RESULTADO FINAL\n ") is None


def test_the_user_accepts_the_proposal_or_the_last_message():
    with pytest.raises(ConversationError):
        _talk().interrupt(Pause.STOPPED).accept()
    assert _talk().record("só isto").interrupt(Pause.STOPPED).accept().result == "só isto"
    kept = _talk(2).record("RESULTADO FINAL\nA").record("troque X").accept()
    assert kept.result == "A" and not kept.agreed
    with pytest.raises(ConversationError):
        kept.resume(4)
    assert kept.resume(4, "troque X").state is State.RUNNING


def test_limits_are_checked():
    for step in (1, 21, 2.0, True, None):
        with pytest.raises(ConversationError):
            _talk(step)
    for task in ("", "  ", None, "x" * 20_001):
        with pytest.raises(ConversationError):
            Conversation.start(task, ("Claude", "Codex"), 4)
    long = _talk(20).record("x" * 100_000)
    assert long.pause is Pause.TOO_LONG and not long.can_continue
    with pytest.raises(ConversationError):
        long.resume(4)


def test_three_ias_take_turns_and_all_the_others_must_agree():
    c = Conversation.start("t", ("Claude", "Codex", "Agy"), 12).record("oi")
    assert c.next_speaker == "Codex" and "outras IAs, Claude e Agy," in c.prompt()
    c = c.record("RESULTADO FINAL\nA").record("DE ACORDO")
    assert c.state is State.RUNNING and not c.agreed and c.next_speaker == "Claude"
    done = c.record("DE ACORDO\nRESULTADO FINAL\nA")
    assert done.state is State.FINISHED and done.agreed and done.result == "A"
    changed = c.record("RESULTADO FINAL\nB").record("DE ACORDO")       # a new version: counting starts again
    assert not changed.agreed and changed.record("DE ACORDO").result == "B"
    assert not c.record("discordo").record("DE ACORDO").record("DE ACORDO").agreed
    waited = c.interrupt(Pause.STOPPED)
    assert waited.resume(3).record("DE ACORDO").agreed                 # stopping alone changes nothing
    assert not waited.resume(3, "mude").record("DE ACORDO").agreed
    for speakers in ((), ("Claude",), ("Claude", "Claude"), ("a", "b", "c", "d"), ("a", "")):
        with pytest.raises(ConversationError):
            Conversation.start("t", speakers, 4)


# ----- running, with a fake IA --------------------------------------------------------------------

class FakeTurn(QObject):
    done = Signal(str, str)
    made = []

    def __init__(self, runner, program, prompt, parent=None):
        super().__init__(parent)
        self.runner, self.prompt, self.stopped = runner, prompt, False
        FakeTurn.made.append(self)

    def start(self):
        pass

    def stop(self):
        self.stopped = True


def _bridge(which=lambda name: name + ".exe"):
    _app()
    FakeTurn.made = []
    return CanvasBridge(InMemoryWorkspaceStore(), lambda: None, terminals=_manager(FakeSpawn()),
                        conversations=conv.ConversationManager(which, FakeTurn))


def _answer(text="", problem=""):
    FakeTurn.made[-1].done.emit(text, problem)


def test_a_conversation_ends_in_a_result_block_that_is_saved():
    bridge = _bridge()
    block_id = bridge.addConversation(0, 0)
    session = bridge.conversation(block_id)
    session.setFirst("Codex")
    session.begin("Escrevam")
    assert session.running and FakeTurn.made[0].runner.name == "Codex"
    _answer("RESULTADO FINAL\nPronto")
    assert FakeTurn.made[1].runner.name == "Claude" and "Pronto" in FakeTurn.made[1].prompt
    assert len(bridge.blocks) == 1
    bridge.newWorkspace()                                  # it goes on behind another workspace
    _answer("DE ACORDO")
    assert session.state == "concluida" and not session.running and bridge.blocks == []
    result = bridge.library.entry("w1").workspace.blocks[-1]
    assert (result.kind, result.text, result.title) == (BlockKind.RESULT, "Pronto", "Resultado final")
    saved = json.dumps(bridge._store.load().library.to_dict(), ensure_ascii=False)
    assert "Pronto" in saved and "Escrevam" not in saved   # the work is kept, the conversation is not


def test_the_limit_shows_a_version_to_evaluate_and_going_on_updates_it():
    bridge = _bridge()
    block_id = bridge.addConversation(0, 0)
    session = bridge.conversation(block_id)
    session.setStep(2)
    session.begin("Escrevam")
    _answer("RESULTADO FINAL\nA")
    _answer("Mude\nRESULTADO FINAL\nB")
    assert session.state == "avaliar" and len(FakeTurn.made) == 2 and "Sua vez" in session.status
    assert [b["title"] for b in bridge.blocks][1:] == ["Resultado para avaliar"]
    assert session.resume("ok")
    _answer("DE ACORDO")          # after guidance this is no agreement
    _answer("RESULTADO FINAL\nC")
    session.accept()
    assert [(b["title"], b["text"]) for b in bridge.blocks][1:] == [("Resultado final", "C")]
    session.restart()
    session.begin("Outra")
    _answer("RESULTADO FINAL\nD")
    session.stop()
    assert FakeTurn.made[-1].stopped and [b["text"] for b in bridge.blocks][1:] == ["C", "D"]


def test_failure_stops_and_the_same_ia_tries_again():
    bridge = _bridge()
    session = bridge.conversation(bridge.addConversation(0, 0))
    session.begin("Escrevam")
    _answer("oi")
    _answer(problem="Limite do plano atingido")
    assert session.state == "avaliar" and session.problem == "Limite do plano atingido" and len(FakeTurn.made) == 2
    session.resume("")
    assert session.problem == "" and FakeTurn.made[-1].runner.name == "Codex"
    _answer("   ")
    assert session.state == "avaliar" and "vazio" in session.problem


def test_sensitive_text_needs_a_second_click_and_a_missing_ia_is_told():
    bridge = _bridge()
    session = bridge.conversation(bridge.addConversation(0, 0))
    session.begin("escreva para ana@exemplo.com")
    assert FakeTurn.made == [] and "e-mail" in session.warning and session.state == "nova"
    session.begin("escreva para bia@exemplo.com")          # another text: asks again
    assert FakeTurn.made == []
    session.begin("escreva para bia@exemplo.com")
    assert len(FakeTurn.made) == 1 and session.warning == ""
    alone = _bridge(lambda name: "x" if name == "claude" else None)
    other = alone.conversation(alone.addConversation(0, 0))
    other.begin("oi")
    assert "Codex não foi encontrado" in other.problem and FakeTurn.made == []


def test_removing_the_block_or_the_workspace_stops_the_ia():
    bridge = _bridge()
    first = bridge.addConversation(0, 0)
    bridge.conversation(first).begin("a")
    bridge.removeBlock(first)
    assert FakeTurn.made[0].stopped and bridge.conversations.running_count == 0
    bridge.conversation(bridge.addConversation(0, 0)).begin("b")
    bridge.newWorkspace()
    bridge.deleteWorkspace("w1")
    assert FakeTurn.made[1].stopped
    with pytest.raises(WorkspaceError):
        Workspace().add(BlockKind.NOTE, 0, 0)[0].set_result("b1", "x", "y")


def test_choosing_who_takes_part_and_who_starts():
    bridge = _bridge(lambda name: "x" if name != "codex" else None)
    session = bridge.conversation(bridge.addConversation(0, 0))
    session.setStep(2)
    assert session.note == ""
    session.toggle("Codex")                                 # two always stay
    session.toggle("Agy")
    assert [p["name"] for p in session.participants if p["chosen"]] == ["Claude", "Codex", "Agy"]
    assert session.step == 3 and "treinar" in session.note
    session.begin("t")
    assert "Codex não foi encontrado" in session.problem and FakeTurn.made == []
    session.toggle("Codex")                                 # a missing IA that is not taking part does not matter
    session.setFirst("Codex")
    session.setFirst("Agy")
    session.begin("t")
    assert FakeTurn.made[0].runner.name == "Agy" and session.conversation.speakers == ("Agy", "Claude")


def test_agy_reads_one_json_line_and_answers_in_the_result_event():
    runner = conv.RUNNERS[2]
    sent = runner.input("olá\nação")
    assert sent.count(b"\n") == 1 and json.loads(sent)["message"]["content"] == "olá\nação"
    ok = '{"event":"init"}\n{"event":"result","result":{"status":"SUCCESS","response":"coração"}}\n'
    assert conv.read_answer("agy", ok.encode(), None) == ("coração", "")
    for bad in ("", "lixo", '{"event":"init"}', "[1]", ok + ok,
                '{"event":"result","result":{"status":"ERROR","error":"limite"}}',
                '{"event":"result","result":{"status":"SUCCESS"}}'):
        answer, problem = conv.read_answer("agy", bad.encode(), None)
        assert answer == "" and problem


# ----- the real process, with Python in place of an IA ----------------------------------------------

def _run(code, command="claude", prompt="olá, ação", stop=False, drawn=None, **runner):
    from PySide6.QtCore import QEventLoop, QTimer
    _app()
    turn = conv.TurnProcess(conv.Runner(command, "Teste", ("-c", code), **runner), sys.executable, prompt)
    got, loop = [], QEventLoop()
    turn.done.connect(lambda *args: (got.append(args), loop.quit()))
    if drawn is not None:
        turn.drawn.connect(lambda png: drawn.append(bytes(png)))
    turn.start()
    QTimer.singleShot(1000 if stop else 15000, lambda: (turn.stop() if stop else None, loop.quit()))
    loop.exec()
    return turn, got


def test_the_prompt_goes_by_stdin_and_api_keys_do_not_go(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "segredo")
    turn, got = _run("import sys,json,os; t=sys.stdin.buffer.read().decode('utf-8'); "
                  "print(json.dumps({'is_error':False,'result':t+'|'+str(os.environ.get('ANTHROPIC_API_KEY'))"
                  "+'|'+str(os.listdir('.'))}))")
    assert got == [("olá, ação|None|[]", "")]
    assert not os.path.exists(turn._folder.path())          # nothing left behind


def test_codex_answer_comes_from_the_file():
    _, got = _run("open('resposta.txt','w',encoding='utf-8').write('coração'); print('registro')", "codex")
    assert got == [("coração", "")]
    assert _run("pass", "codex")[1][0][0] == ""


def test_codex_receives_images_and_draws(tmp_path, monkeypatch):
    from tests.test_images_and_pages import PNG
    _, got = _run("open('resposta.txt','w').write(str(len(open('imagem-e1.png','rb').read())))", "codex",
                  images=(("imagem-e1.png", PNG),))
    assert got == [(str(len(PNG)), "")]
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    code = ("import os,json; print(json.dumps({'type':'thread.started','thread_id':'t-1'})); "
            "d=os.path.join(os.environ['CODEX_HOME'],'generated_images','t-1'); os.makedirs(d); "
            f"open(os.path.join(d,'call_1.png'),'wb').write({PNG!r}); open('resposta.txt','w').write('pronto')")
    drawn = []
    assert _run(code, "codex", draws=True, drawn=drawn)[1] == [("pronto", "")]
    assert len(drawn) == 1 and drawn[0].startswith(b"\x89PNG")
    assert (tmp_path / "generated_images" / "t-1" / "call_1.png").exists()         # the user's: only copied
    drawn.clear()
    _, got = _run("open('resposta.txt','w').write('sem limite hoje')", "codex", draws=True, drawn=drawn)
    assert not drawn and got[0][0] == "" and "sem limite hoje" in got[0][1]


@pytest.mark.parametrize("code", ["import sys; sys.stderr.write('caiu'); sys.exit(3)", "print('lixo')",
                                  "print('{\"is_error\": true, \"result\": \"limite\"}')", "print('{\"result\": \"x\"}')"])
def test_anything_unexpected_is_a_problem_and_never_an_answer(code):
    _, got = _run(code)
    assert got[0][0] == "" and got[0][1]


def test_stop_ends_the_process_without_reporting():
    from PySide6.QtCore import QProcess
    turn, got = _run("import time; time.sleep(30)", stop=True)
    assert not os.path.exists(turn._folder.path())
    assert got == [] and turn._process.state() == QProcess.ProcessState.NotRunning


def test_no_tools_and_no_dangerous_flags():
    for runner in conv.RUNNERS:
        assert not [a for a in runner.arguments if "dangerous" in a or "bypass" in a or "yolo" in a]
    claude, codex, agy = (r.arguments for r in conv.RUNNERS)
    assert claude[claude.index("--tools") + 1] == "" and codex[codex.index("--sandbox") + 1] == "read-only"
    assert "shell_tool" in codex and [r.command for r in conv.RUNNERS] == ["claude", "codex", "agy"]
    rules = json.loads(agy[agy.index("--settings") + 1])["permissions"]
    assert {"command(*)", "read_file(*)", "write_file(*)", "read_url(*)", "mcp(*)"} <= set(rules["deny"])
    assert rules["allow"] == [] and "--sandbox" in agy


def test_screen_of_the_conversation_and_the_result():
    bridge = _bridge()
    block_id = bridge.addConversation(0, 0)
    widget, messages = _screen(bridge)
    root = widget.rootObject()
    _find(root, "conversationTask").setProperty("text", "Escrevam")
    _find(root, "join_Agy").clicked.emit()
    for width in (720, 420):                               # nothing is cut, even in a narrow block
        bridge.resizeBlock(block_id, width, 560)
        for _ in range(5):
            _app().processEvents()
        for name in ("beginConversation", "conversationOptions"):   # text widths depend on the font
            item, view = _find(root, name), _find(root, "block_" + block_id)
            right = item.mapToItem(view, item.width(), 0).x()
            assert 0 < right <= view.width(), (name, width, right)
    _find(root, "join_Agy").clicked.emit()
    _app().processEvents()
    _find(root, "beginConversation").clicked.emit()
    _app().processEvents()
    assert _find(root, "stopConversation").isVisible() or _find(root, "stopConversation").property("visible")
    session = bridge.conversation(block_id)
    session.stop()
    assert not _find(root, "acceptConversation").property("visible")
    _find(root, "resumeConversation").clicked.emit()
    _answer("RESULTADO FINAL\nPronto")
    _answer("DE ACORDO")
    _app().processEvents()
    assert _find(root, "resultText").property("text") == "Pronto"
    assert "não garante" in _find(root, "conversationStatus").property("text")
    assert messages == []
    widget.deleteLater()


def test_closing_the_window_asks_when_the_ias_are_talking():
    from PySide6.QtGui import QCloseEvent
    from pluribus.desktop.app import MainWindow
    _app()
    window = MainWindow(terminals=_manager(FakeSpawn()), terminals_available=False)
    window.canvas_bridge._conversations = conv.ConversationManager(lambda name: "x", FakeTurn)
    window.canvas_bridge.conversations.session("b1").begin("oi")
    asked = []
    window.confirm_close_terminals = lambda *counts: asked.append(counts) or False
    event = QCloseEvent()
    window.closeEvent(event)
    assert asked == [(0, 1, False)] and not event.isAccepted() and window.canvas_bridge.conversations.running_count == 1
    window.confirm_close_terminals = lambda *counts: True
    window.close()
    assert window.canvas_bridge.conversations.running_count == 0


def test_an_ia_that_keeps_writing_is_not_cut_but_a_silent_one_is(monkeypatch):
    import sys
    from PySide6.QtTest import QTest
    _app()
    monkeypatch.setattr(conv, "TURN_TIMEOUT_MS", 1500)
    writing = "import time,sys\nfor _ in range(12): print('.', file=sys.stderr, flush=True); time.sleep(.25)\nprint('{\"is_error\": false, \"result\": \"ok\"}')"
    for code, expected in ((writing, ("ok", "")), ("import time; time.sleep(20)", ("", "Teste demorou demais e foi interrompido."))):
        got = []
        turn = conv.TurnProcess(conv.Runner("claude", "Teste", ("-c", code)), sys.executable, "oi")
        turn.done.connect(lambda *a: got.append(a))
        turn.start()
        for _ in range(120):
            QTest.qWait(50)
            if got:
                break
        assert got == [expected]
