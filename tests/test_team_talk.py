"""1.0: the user sees the IAs talking, in the demands and from the terminals."""
import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from pluribus import conversar
from pluribus.bridge import McpOutbox
from pluribus.bridge.protocol import pipe_name
from pluribus.bridge.server import BridgeServer
from pluribus.desktop.team_talk import INSTRUCTION_FILES, PIPE_VARIABLE, TeamTalk, prepare_folder
from tests.fakes_ai import ADJUST, APPROVE, FakeAi, app, delivery, plan, pump
from tests.test_automatic_demands import TWO, Bench


def test_a_demand_reads_as_a_conversation(tmp_path):
    votes = iter([ADJUST, APPROVE])

    def answer(command, prompt):
        if "Você é o CEO" in prompt:
            return plan(TWO, ["gemini"])
        return next(votes) if "Rodada de discussão" in prompt else delivery(f"texto de {command}")
    bench = Bench(tmp_path, answer)
    bench.run("Fazer um post")
    talk = [(m["from"], m["to"]) for m in bench.bridge.teamMessages]
    assert talk == [("Você", "Claude (CEO)"), ("Claude (CEO)", "Time"), ("Claude (CEO)", "ChatGPT"), ("ChatGPT", "Claude"),
                    ("Claude (CEO)", "Claude"), ("Claude", "Gemini"), ("Gemini", "Claude"), ("Claude", "Gemini"),
                    ("Gemini", "Claude"), ("Time", "Você")]
    texts = [m["text"] for m in bench.bridge.teamMessages]
    assert "• curto" in " ".join(texts) and "Aprovo esta versão." in texts and any("Refiz" in t for t in texts)


def test_who_is_writing_is_shown_at_once(tmp_path):
    bench = Bench(tmp_path)
    bench.ai.hold = True
    bench.run()
    bench.ai.turns[-1].finish()
    pump()
    live = bench.bridge.teamLive
    assert (live[0]["from"], live[0]["to"]) == ("ChatGPT", "Claude")
    assert bench.bridge.teamMessages[-1]["to"] == "ChatGPT" and bench.bridge.teamMessages[-1]["text"] == "Escreva"
    bench.ai.turns[-1].piece.emit('{"entrega": "Era uma')
    assert bench.bridge.teamLive[0]["text"] == "Era uma"


def _talk(answer=lambda command, prompt: f"resposta de {command}", **more):
    ai = FakeAi(answer, **more)
    return ai, TeamTalk(ai.service)


def test_an_ia_of_a_terminal_asks_another_and_the_talk_is_remembered():
    ai, talk = _talk()
    first = talk.ask("codex", "Vai chover?", "claude")
    assert first["ok"] and talk.live()[0]["from"] == "ChatGPT (Codex)" and talk.working
    pump()
    assert talk.handle("talk_result", {"id": first["id"]}) == {
        "ok": True, "state": "done", "from": "ChatGPT (Codex)", "text": "resposta de codex"}
    talk.ask("agy", "O Codex disse isso. Concorda?", "claude")
    pump()
    assert "resposta de codex" in ai.asked[1][1] and "Claude está falando com você" in ai.asked[1][1]
    assert [(m["from"], m["to"]) for m in talk.messages()] == [
        ("Claude", "ChatGPT (Codex)"), ("ChatGPT (Codex)", "Claude"), ("Claude", "Gemini (Agy)"), ("Gemini (Agy)", "Claude")]
    assert talk.live() == [] and not talk.working


def test_what_the_terminals_may_not_do():
    ai, talk = _talk(installed=("claude",))
    assert "app dele" in talk.ask("muse", "oi")["error"] and "Escolha" in talk.ask("outra", "oi")["error"]
    assert "não está instalado" in talk.ask("agy", "oi")["error"]
    assert "sensíveis" in talk.ask("claude", "CPF 529.982.247-25")["error"] and ai.asked == []
    ai.hold = True
    assert all(talk.ask("claude", f"m{n}")["ok"] for n in range(3)) and "demais" in talk.ask("claude", "m4")["error"]
    talk.close()
    assert not talk.working


def test_the_command_goes_through_the_private_pipe(tmp_path):
    """For real: another process, the pipe and the app side."""
    app()
    ai, talk = _talk()
    name = f"{pipe_name()}-t{uuid.uuid4().hex[:8]}"
    server = BridgeServer(McpOutbox(), name=name, talk=talk)
    assert server.start(), server.problem
    question = tmp_path / "pergunta.txt"
    question.write_text('Você "concorda"? Ação & reação', encoding="utf-8")
    environment = {**os.environ, PIPE_VARIABLE: name, "PYTHONPATH": str(Path(__file__).parents[1] / "src")}
    got = {}

    def run():
        got["done"] = subprocess.run([sys.executable, "-m", "pluribus.conversar", "--de", "claude", "--para", "agy", "--arquivo",
                                      str(question)], capture_output=True, env=environment, timeout=30, cwd=tmp_path)
    thread = threading.Thread(target=run)
    thread.start()
    end = time.monotonic() + 30
    while thread.is_alive() and time.monotonic() < end:
        pump(2)
        time.sleep(0.005)
    thread.join(1)
    server.stop()
    assert got["done"].returncode == 0, got["done"].stderr.decode("utf-8")
    assert got["done"].stdout.decode("utf-8").replace("\r", "").strip() == "Gemini (Agy) respondeu:\n\nresposta de agy"
    assert talk.messages()[0]["text"] == 'Você "concorda"? Ação & reação'


def test_a_long_answer_is_picked_up_later(capsys):
    class Client:
        replies = [{"ok": True, "state": "working", "from": "Gemini (Agy)", "text": ""}]

        def request(self, op, **fields):
            return self.replies[0]
    assert conversar.wait(Client(), "t3", 0) == 0 and "--esperar t3" in capsys.readouterr().out
    Client.replies = [{"ok": True, "state": "failed", "from": "Gemini (Agy)", "text": "limite"}]
    assert conversar.wait(Client(), "t3", 0) == 1


def test_only_inside_pluribus(monkeypatch, capsys):
    monkeypatch.delenv(PIPE_VARIABLE, raising=False)
    assert conversar.main(["--para", "agy", "oi"]) == 1 and "dentro do Pluribus" in capsys.readouterr().err


def test_the_bridge_of_claude_desktop_does_not_open_talks():
    app()
    reply = BridgeServer(McpOutbox(), name="x").handle("talk", {"to": "agy", "text": "oi"})
    assert not reply["ok"]


def test_the_folder_teaches_the_ias_and_keeps_what_the_user_wrote(tmp_path):
    folder = prepare_folder(tmp_path / "terminais", r"C:\Meu Python\python.exe")
    for name in INSTRUCTION_FILES:
        text = (folder / name).read_text(encoding="utf-8")
        assert '"C:/Meu Python/python.exe" -m pluribus.conversar' in text and "não abra outra sessão" in text
    path = folder / "CLAUDE.md"
    path.write_text("Minha regra\n" + path.read_text(encoding="utf-8") + "Outra regra\n", encoding="utf-8")
    prepare_folder(folder, r"D:\novo\python.exe")
    text = path.read_text(encoding="utf-8")
    assert text.startswith("Minha regra\n") and text.endswith("Outra regra\n")
    assert "D:/novo" in text and "Meu Python" not in text and text.count("# Você está num terminal") == 1


def test_the_canvas_shows_the_talk_by_itself(tmp_path):
    from tests.test_window_v1 import Bench as Window
    b = Window(tmp_path)
    w = b.window
    canvas = w.canvas_bridge
    canvas.addNote(50, 60)
    b.ai.hold = True
    w._start_demand("um post")
    pump()
    block = canvas.blocks[-1]
    assert block["kind"] == "time" and block["x"] >= 330 and canvas.hasTeamBlock
    w.show_page("integrate")
    pump()
    b.ai.turns[-1].piece.emit("x")
    w.flow_bridge.progressChanged.emit()
    chat = b.item(w.canvas_page, "teamChat")
    assert chat.property("messages")[0]["from"] == "Você" and len(chat.property("live")) == 1
    canvas.removeBlock(block["id"])
    w.flow_bridge.refresh()
    assert not canvas.hasTeamBlock                       # the user closed it: it stays closed
    w.team_talk.ask("agy", "oi", "claude")
    pump()
    assert canvas.hasTeamBlock and canvas.team["tab"] == "terminais"
    canvas.showTalk("demanda")
    assert canvas.team["messages"][0]["from"] == "Você"
    w.flow_bridge.pauseAutomatic()
    w.team_talk.close()
    w.close()


def test_the_terminals_open_where_the_command_works(tmp_path, monkeypatch):
    from pluribus.desktop import app as desktop
    from tests.test_window_v1 import Bench as Window
    monkeypatch.setattr(desktop, "EXTRA_ENVIRONMENT", environment := {})
    b = Window(tmp_path)
    w = b.window
    w._let_terminals_talk(tmp_path / "terminais")
    terminal = w.canvas_bridge.terminals.session("b9")
    calls = []
    monkeypatch.setattr(terminal, "_spawn", lambda command, folder, *size: calls.append(folder) or (_ for _ in ()).throw(OSError()))
    terminal.start()
    assert calls == [str(tmp_path / "terminais")] and w.talk_server.listening
    monkeypatch.setenv(PIPE_VARIABLE, environment[PIPE_VARIABLE])
    got = []
    thread = threading.Thread(target=lambda: got.append(conversar.main(["--de", "claude", "--para", "codex", "oi"])))
    thread.start()
    end = time.monotonic() + 20
    while thread.is_alive() and time.monotonic() < end:
        pump(2)
        time.sleep(0.005)
    assert got == [0] and w.canvas_bridge.team["messages"][0]["to"] == "ChatGPT (Codex)"
    w.close()
    assert not w.talk_server.listening
