"""1.0: the IAs may read the whole memory when the user opens it; writing always asks."""
import json
from dataclasses import replace

import pytest

from pluribus import conversar
from pluribus.desktop.team_talk import PIPE_VARIABLE
from pluribus.orchestration.sensitive import find_sensitive, sensitive_values
from pluribus.settings import SettingsStore, UserSettings
from tests.fakes_ai import delivery, plan, pump
from tests.test_brain_keeper import _snapshot
from tests.test_window_v1 import Bench


def _open(b, opened=True):
    b.window.brain_open_check.setChecked(opened)
    b.window._set_brain_open(opened)
    pump()
    return b.window


def _button(box, text):
    next(button for button in box.buttons() if button.text() == text).click()
    pump()


# ----- the choice -----

def test_only_a_yes_in_the_file_opens_the_memory(tmp_path):
    store = SettingsStore(tmp_path / "s.json")
    assert store.load().settings.brain_open is False                       # no file: a new person
    (tmp_path / "s.json").write_text('{"schema_version": 1, "area_levels": {"04-Pessoal": "local_only"}}', encoding="utf-8")
    assert store.load().settings.brain_open is False                       # no answer in the file
    store.save(replace(store.load().settings, brain_open=True))
    assert store.load().settings.brain_open is True and json.loads((tmp_path / "s.json").read_text())["brain_open"] is True
    with pytest.raises(TypeError):
        UserSettings(brain_open="sim")


def test_the_switch_opens_every_area_and_gives_the_levels_back(tmp_path):
    b = Bench(tmp_path)
    w = b.window
    levels = dict(w.settings.area_levels)
    assert "Jogos" not in w._brain_for("corrida, jogos e interesses")
    w = _open(b)
    assert "interesses.md" in w._brain_for("corrida, jogos e interesses")
    assert w.area_levels_box.isHidden() and b.store.load().settings.brain_open
    _open(b, False)
    assert not w.area_levels_box.isHidden() and dict(w.settings.area_levels) == levels
    assert "interesses.md" not in w._brain_for("corrida, jogos e interesses")
    w.close()


def test_the_assistant_and_claude_desktop_read_without_asking(tmp_path):
    b = Bench(tmp_path)
    w = _open(b)
    w.assistant.send("o que você sabe da minha corrida e dos meus interesses?")
    pump()
    assert "interesses.md" in b.ai.asked[-1][1]
    assert "interesses.md" in w.bridge_server.handle("consult", {"text": "corrida e interesses"})["text"]
    w.close()


def test_a_new_brain_asks_about_reading_and_no_answer_keeps_it_closed(tmp_path, monkeypatch):
    from pluribus.desktop import app as desktop
    b = Bench(tmp_path)
    b.window.close()
    b.store.save(UserSettings())
    w = b.window = b.open()
    monkeypatch.setattr(desktop.QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: str(tmp_path / "Cerebro")))
    w._choose_memory_from_home()
    w.reading_box.close()
    assert not w.settings.brain_open
    w._choose_memory_from_home()
    _button(w.reading_box, "Liberar a leitura")
    assert b.store.load().settings.brain_open
    w.close()


# ----- demands -----

def test_what_is_in_the_brain_does_not_stop_a_demand(tmp_path):
    note = tmp_path / "Cerebro/04-Pessoal/contato.md"
    for opened in (False, True):
        b = Bench(tmp_path)
        note.write_text("# Contato\n\nLigar para (11) 99999-1234 e pagar R$ 500,00.\n", encoding="utf-8")
        w = _open(b, opened)
        if not opened:
            w._set_area_level("04-Pessoal", "free")
        before = b.ai.answer

        def answer(command, prompt):
            if "Você é o CEO" in prompt:
                return plan([("e1", "claude", "Escreva", ["04-Pessoal/contato.md"], [])], ["chatgpt"])
            return delivery("Ligue para (11) 99999-1234.") if "Você faz parte" in prompt and "Rodada" not in prompt \
                else before(command, prompt)
        b.ai.answer = answer
        w._start_demand("um lembrete")
        pump()
        assert w.flow_bridge.state["stage"] == ("final" if opened else "package")      # by area, it still asks
        w.close()


def test_what_the_user_types_is_still_checked():
    text = "Tel (11) 99999-1234 e CPF 529.982.247-25"
    known = sensitive_values("no cérebro: (11) 99999-1234")
    assert [f.kind.value for f in find_sensitive(text)] == ["CPF", "telefone"]
    assert [f.kind.value for f in find_sensitive(text, known)] == ["CPF"]


# ----- the terminals -----

def _command(w, monkeypatch, capsys, *arguments):
    """The real command, with the pipe replaced by a direct call."""
    monkeypatch.setenv(PIPE_VARIABLE, "x")

    class Client:
        def __init__(self, name, key=""):
            pass

        def request(self, op, **fields):
            from pluribus.bridge.protocol import PROTOCOL_VERSION, check_request
            check_request({"v": PROTOCOL_VERSION, "op": op, **fields})
            return w.team_talk.handle(op, fields)
    monkeypatch.setattr(conversar, "BridgeClient", Client)
    code = conversar.main(list(arguments), wait_s=0)
    said = capsys.readouterr()
    pump()
    return code, said.out + said.err


def test_the_terminals_read_the_brain_in_plain_sight(tmp_path, monkeypatch, capsys):
    b = Bench(tmp_path)
    w = b.window
    before = _snapshot(tmp_path / "Cerebro")
    assert "interesses" not in _command(w, monkeypatch, capsys, "--de", "claude", "--cerebro")[1]
    assert _command(w, monkeypatch, capsys, "--ler", "04-Pessoal/interesses.md")[0] == 1       # closed: not even by name
    w = _open(b)
    listed = _command(w, monkeypatch, capsys, "--de", "claude", "--cerebro")[1]
    path = next(line[2:].split(" — ")[0] for line in listed.splitlines() if "interesses.md" in line)
    code, text = _command(w, monkeypatch, capsys, "--de", "codex", "--ler", path)
    assert code == 0 and text.strip() == (tmp_path / "Cerebro" / path).read_text(encoding="utf-8").strip()
    assert path in _command(w, monkeypatch, capsys, "--de", "claude", "--cerebro", "corrida", "interesses")[1]
    for bad in ("../settings.json", str(tmp_path / "settings.json"), "04-Pessoal/../../x.md", "04-Pessoal/outro.md"):
        assert _command(w, monkeypatch, capsys, "--ler", bad)[0] == 1
    shown = w.team_talk.messages()
    assert shown[-1]["from"] == "Cérebro" and path in shown[-1]["text"] and shown[-2]["from"] == "Claude"
    assert b.ai.asked == [] and w.team_talk._spent == 0 and _snapshot(tmp_path / "Cerebro") == before
    w.team_talk.ask("codex", "O que acha da minha corrida e dos meus interesses?", "claude")
    pump()
    assert path in b.ai.asked[-1][1]                                        # and the IA that answers reads too
    w.close()


def test_a_terminal_only_proposes_to_write(tmp_path, monkeypatch, capsys):
    b = Bench(tmp_path)
    w = _open(b)
    before = _snapshot(tmp_path / "Cerebro")
    code, said = _command(w, monkeypatch, capsys, "--de", "codex", "--guardar", "Decidi pintar a varanda. Tel (11) 99999-1234")
    key = said.split("--esperar ")[1].strip()
    assert code == 0 and "Nada foi salvo" in said and _snapshot(tmp_path / "Cerebro") == before
    assert "sensíveis" in w.write_box.informativeText() and "Decidi pintar a varanda" in w.write_box.informativeText()
    assert w.write_box.defaultButton().text() == "Não salvar"
    w.write_box.close()                                                    # closing is a no
    pump()
    code, said = _command(w, monkeypatch, capsys, "--esperar", key)
    assert code == 1 and "preferiu não salvar" in said and _snapshot(tmp_path / "Cerebro") == before
    said = _command(w, monkeypatch, capsys, "--de", "codex", "--guardar", "Decidi pintar a varanda.")[1]
    _button(w.write_box, "Salvar no cérebro")
    assert "Salvo em" in _command(w, monkeypatch, capsys, "--esperar", said.split("--esperar ")[1].strip())[1]
    assert _snapshot(tmp_path / "Cerebro") != before
    w.close()


def test_too_many_requests_to_write_are_refused(tmp_path):
    b = Bench(tmp_path)
    submit = b.window.write_requests.submit
    b.window.write_requests._ask = lambda *request: None                   # the user is away
    assert submit("", "x")[0] is False and submit("a" * 20_001, "x")[0] is False
    assert [submit(f"texto {n}", "x")[0] for n in range(6)] == [True] * 5 + [False]
    b.window.close()


def test_the_conversation_between_ias_reads_the_brain(tmp_path):
    b = Bench(tmp_path)
    w = _open(b)
    prompts = []

    class Turn:
        def __init__(self, runner, program, prompt, parent):
            from PySide6.QtCore import QObject, Signal

            class Real(QObject):
                done = Signal(str, str)

                def start(self):
                    prompts.append(prompt)

                def stop(self):
                    pass
            self.real = Real(parent)
    conversations = w.canvas_bridge.conversations
    conversations.programs = lambda: {"claude": "c", "codex": "x", "agy": "a"}
    conversations._make_turn = lambda *arguments: Turn(*arguments).real
    session = conversations.session("b1")
    session.begin("Falem da minha corrida e dos meus interesses")
    assert session.problem == "" and "interesses.md" in prompts[0]
    conversations.stop_all()
    w.close()
