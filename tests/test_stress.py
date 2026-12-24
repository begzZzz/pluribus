"""1.0: what broke in the stress tests of 23/12/2026, kept as tests."""
import json
import os
import sys
import time
from datetime import datetime

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtTest import QTest

from pluribus import files
from pluribus.assistant.chat import Chat, ChatStore, Message, for_speech, parse_reply
from pluribus.desktop import conversations
from pluribus.desktop.ai_service import RETRY_AFTER, AiService
from pluribus.desktop.screen_text import LINE, for_screen
from pluribus.desktop.team_talk import prepare_folder
from pluribus.memory.keeper import BrainKeeper, KeeperError
from pluribus.memory.retrieval import context_for
from pluribus.orchestration.answer import parse_answer
from pluribus.orchestration.consensus import parse_vote
from pluribus.orchestration.history import HistoryError
from pluribus.orchestration.page import find_site
from pluribus.orchestration.sensitive import find_sensitive
from pluribus.settings import SettingsStore, UserSettings
from tests.fakes_ai import APPROVE, FakeAi, app, delivery, plan, pump
from tests.test_automatic_demands import Bench
from tests.test_brain_keeper import FREE, WHEN, _brain, _keeper


# ----- texts that froze the window -----

def test_long_paragraphs_are_broken_only_on_the_screen():
    text = "palavra " * 5_000
    shown = for_screen(text)
    assert max(map(len, shown.split("\n"))) <= LINE and shown.replace("\n", " ").split() == text.split()
    assert for_screen("x" * 4_000).replace("\n", "") == "x" * 4_000
    assert for_screen("curto\nnormal") == "curto\nnormal"


def test_a_demand_keeps_the_original_text(tmp_path):
    b = Bench(tmp_path)
    text = "palavra " * 3_000
    b.bridge.startAutomatic(text)
    assert b.bridge.session.demand == text.strip() and "\n" in b.bridge.state["demand"]
    b.bridge.close()


@pytest.mark.parametrize("read", [find_sensitive, parse_vote, parse_answer, parse_reply, find_site, for_speech])
def test_strange_answers_are_read_quickly(read):
    size = 120_000
    began = time.monotonic()
    for text in ("a" * size, "{" * size, "`" * size, " " * size, "\n" * size, '{"entrega":' * (size // 11), "[" * size,
                 "a@" * (size // 2), "R$ 1.000,00 " * (size // 12), "# " * (size // 2), '{"voto": ' * (size // 9)):
        read(text)
    assert time.monotonic() - began < 30     # it took minutes, or never ended


def test_an_address_after_a_long_word_is_still_found():
    found = find_sensitive("A" * 50_000 + " fale com ana.b+x@exemplo.com.br\n(11) 99999-1234, R$ 5,00")
    assert [f.line for f in found] == [1, 2, 2] and found[0].kind.name == "EMAIL"


# ----- the memory -----

def test_a_question_reads_again_only_what_changed(tmp_path, monkeypatch):
    memory = _brain(tmp_path)
    levels = {"03-Projetos": FREE}
    context_for(memory, levels, "blog")
    opened, read = [], memory.read
    monkeypatch.setattr(memory, "read", lambda path: opened.append(path) or read(path))
    assert context_for(memory, levels, "blog").files == ("03-Projetos/blog.md",) and opened == []
    (tmp_path / "03-Projetos/blog.md").write_text("# Projeto Blog\n\nAgora são três posts por semana.\n", encoding="utf-8")
    assert "três posts" in context_for(memory, levels, "blog").to_prompt() and opened == ["03-Projetos/blog.md"]


def test_a_damaged_record_of_a_change_does_not_stop_the_others(tmp_path):
    memory, keeper = _keeper(tmp_path)
    saved = keeper.save(keeper.plan("Decidi pintar a varanda.", "x", WHEN), WHEN)
    record = keeper.backups / "alteracoes" / saved.save_id / "alteracao.json"
    for damaged in ('"x"', "[]", '{"root": 1}', json.dumps({"id": "a", "when": "b", "title": "c", "root": str(memory.root), "files": [1]})):
        record.write_text(damaged, encoding="utf-8")
        assert keeper.changes() == []
        with pytest.raises(KeeperError):
            keeper.undo(saved.save_id)


def test_what_a_power_cut_left_in_the_memory_is_removed_later(tmp_path):
    memory, keeper = _keeper(tmp_path)
    old, new = (memory.root / "03-Projetos" / f".pluribus-{name}.tmp" for name in ("velho", "novo"))
    old.write_text("x"), new.write_text("x")
    os.utime(old, (1, 1))
    keeper.save(keeper.plan("Decidi pintar a varanda.", "x", WHEN), WHEN)
    assert not old.exists() and new.exists()


# ----- damaged files -----

def test_damaged_settings_come_back_from_the_previous_ones(tmp_path):
    store = SettingsStore(tmp_path / "s.json")
    store.save(UserSettings(memory_path="C:\\Cerebro"))
    store.save(UserSettings(memory_path="C:\\Cerebro", reduce_motion=True))
    for damaged in (b"\xff\xfe\x00", b"", b"[" * 5_000, b"null"):
        store.path.write_bytes(damaged)
        loaded = store.load()
        assert loaded.settings.memory_path == "C:\\Cerebro" and "recovered" in loaded.problems
    store.save(loaded.settings)
    assert store.load().problems == () and store.path.with_name("s.json.invalid").exists()


def test_a_damaged_conversation_or_demand_is_left_out(tmp_path):
    chats = ChatStore(tmp_path / "c")
    chat = Chat.new(datetime(2026, 12, 23)).add(Message("user", "oi"))
    chats.save(chat)
    path = tmp_path / "c" / f"{chat.chat_id}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    for messages in ([], [{**data["messages"][0], "text": 5}]):
        path.write_text(json.dumps({**data, "messages": messages}), encoding="utf-8")
        assert chats.load(chat.chat_id) is None and chats.list() == []
    b = Bench(tmp_path)
    b.bridge.startAutomatic("um post")
    pump(200)
    record = b.store.list()[0]
    path = tmp_path / "demandas" / record.demand_id / "demanda.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    for change in ({"plan": None}, {"artifact": 5}, {"demand": ["x"]}):
        path.write_text(json.dumps({**data, "session": {**data["session"], **change}}), encoding="utf-8")
        with pytest.raises(HistoryError):
            b.store.load(record.demand_id, lambda _path: "")
    path.write_text(json.dumps({**data, "updated": 3}), encoding="utf-8")
    assert b.store.list() == ()


def test_a_file_held_by_another_program_is_tried_again(tmp_path, monkeypatch):
    real, tries = os.replace, []

    def held(source, target):
        tries.append(1)
        if len(tries) < 3:
            raise PermissionError(13, "em uso")
        real(source, target)
    monkeypatch.setattr(files.os, "replace", held)
    files.write_atomic(tmp_path / "x.md", b"novo")
    assert (tmp_path / "x.md").read_bytes() == b"novo" and len(tries) == 3
    monkeypatch.setattr(files, "WAITS", ())
    monkeypatch.setattr(files.os, "replace", lambda *_: (_ for _ in ()).throw(PermissionError()))
    with pytest.raises(PermissionError):
        files.write_atomic(tmp_path / "x.md", b"outro")
    assert (tmp_path / "x.md").read_bytes() == b"novo" and [p.name for p in tmp_path.iterdir()] == ["x.md"]


def test_instructions_of_the_user_in_another_encoding_are_kept(tmp_path):
    (tmp_path / "AGENTS.md").write_bytes("Fale em português, com atenção.".encode("cp1252"))
    prepare_folder(tmp_path, "python")
    assert "com atenção." in (tmp_path / "AGENTS.md").read_text(encoding="utf-8")


# ----- demands -----

def test_a_fresh_plan_replaces_the_request_in_progress(tmp_path):
    b = Bench(tmp_path)
    b.ai.hold = True
    b.bridge.startAutomatic("um post")
    pump()
    late = b.ai.turns[-1]
    b.bridge.requestFreshPlan()
    b.bridge.approveAndSend(False)               # already sent: a second click sends nothing
    pump()
    assert b.ai.stopped == 1 and len(b.ai.asked) == 2 and not late.alive
    b.ai.hold = False
    b.ai.turns[-1].finish()
    pump(200)
    assert b.bridge.state["stage"] == "final"
    b.bridge.close()


def test_an_ia_that_was_failing_takes_part_again_after_resuming(tmp_path):
    down = {"codex", "agy"}

    def answer(command, prompt):
        if command in down:
            raise RuntimeError("limite do plano")
        if "Você é o CEO" in prompt:
            name = {"codex": "chatgpt"}.get(command, command)
            return plan([("e1", name, "Escreva", [], [])], [name])
        return APPROVE if "Rodada de discussão" in prompt else delivery("ok")
    b = Bench(tmp_path, answer)
    for name in ("chatgpt", "gemini"):
        b.ai.service.ask(name, "oi")
    pump()
    assert b.ai.service.usable() == ("claude",)
    down.add("claude")
    b.bridge.startAutomatic("um post")
    pump(200)
    assert b.bridge.state["paused"] and list(b.bridge.session.team) == ["claude", "muse"]
    down.discard("codex")                        # Claude is still down, but ChatGPT is back
    b.bridge.resumeAutomatic()
    pump(200)
    assert b.bridge.state["stage"] == "final"
    b.bridge.close()


def test_a_failure_does_not_leave_an_ia_out_forever():
    now = [0.0]
    ai = FakeAi(lambda *_: (_ for _ in ()).throw(RuntimeError("sem internet")))
    service = AiService(which=lambda name: name, make_turn=ai.service._make_turn, clock=lambda: now[0])
    service.ask("claude", "oi")
    pump()
    assert "claude" not in service.usable()
    now[0] = RETRY_AFTER
    assert "claude" in service.usable() and service.state("claude")[0] == "failed"


def test_an_old_demand_leaves_the_memory(tmp_path):
    b = Bench(tmp_path)
    b.bridge.startAutomatic("um post")
    pump(200)
    gone = []
    b.bridge.delivery.destroyed.connect(lambda *_: gone.append(True))
    b.bridge.startAutomatic("outro")
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert gone
    pump(200)
    b.bridge.close()


# ----- real programs behaving badly -----

@pytest.mark.parametrize("live", [False, True])
@pytest.mark.parametrize("code, said", [
    ("import sys\nwhile True: sys.stderr.write('erro\\n' * 500)", "grande demais"),
    ("import sys\nwhile True: sys.stdout.write('a' * 5000)", "grande demais"),
    ("print('[' * 100000)", "formato"),
])
def test_a_program_that_misbehaves_ends_with_one_answer(monkeypatch, live, code, said):
    app()
    runner = conversations.LIVE_CLAUDE if live else conversations.RUNNERS[0]
    from dataclasses import replace
    turn = conversations.TurnProcess(replace(runner, arguments=("-c", code)), sys.executable, "oi")
    answers = []
    turn.done.connect(lambda answer, problem: answers.append(problem))
    turn.start()
    end = time.monotonic() + 15
    while not answers and time.monotonic() < end:
        QTest.qWait(20)
    QTest.qWait(50)
    assert len(answers) == 1 and said in answers[0]
