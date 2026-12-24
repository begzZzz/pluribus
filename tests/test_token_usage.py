"""1.0: what a demand spent in tokens, and the CEO's advice on spending less."""
import json

import pytest

from pluribus.assistant.intents import Action, parse
from pluribus.desktop import conversations as conv
from pluribus.orchestration.usage import account, parse_advice, tokens
from tests.fakes_ai import app, pump
from tests.test_automatic_demands import Bench, commands, standard

USAGE = {"claude": (1000, 400, 200), "codex": (5000, 0, 1500), "agy": (20000, 8000, 300)}
ADVICE = '```json\n{"analise": "Vale a pena: peça um texto menor.", "pedido": "Post de até 600 caracteres."}\n```'


def answers(command, prompt):
    return ADVICE if "gastar menos tokens" in prompt else standard(command, prompt)


def _finished(tmp_path, answer=answers, usage=USAGE):
    bench = Bench(tmp_path, answer)
    bench.ai.usage = dict(usage)
    bench.run("Um post sobre pão")
    assert bench.s["stage"] == "final"
    return bench


# ----- what each program prints -----

def test_each_program_tells_its_tokens_in_its_own_way():
    claude = {"type": "result", "is_error": False, "result": "x", "usage": {
        "input_tokens": 10, "cache_creation_input_tokens": 500, "cache_read_input_tokens": 90, "output_tokens": 40}}
    assert conv.read_usage("claude", json.dumps(claude).encode()) == (600, 90, 40)
    assert conv.read_usage("claude", b'{"type":"system"}\n' + json.dumps(claude).encode()) == (600, 90, 40)
    codex = (b'aviso solto\n{"type":"thread.started","thread_id":"t"}\n{"type":"turn.completed","usage":{"input_tokens":700,'
             b'"cached_input_tokens":600,"output_tokens":50,"reasoning_output_tokens":30}}\n')
    assert conv.read_usage("codex", codex) == (700, 600, 50)
    agy = (b'{"event":"init"}\n{"event":"result","result":{"status":"SUCCESS","response":"a","usage":{"input_tokens":10522,'
           b'"output_tokens":354,"thinking_tokens":329,"cache_read_tokens":8112,"total_tokens":10876}}}\n')
    assert conv.read_usage("agy", agy) == (10522, 8112, 354)


@pytest.mark.parametrize("command", ["claude", "codex", "agy"])
@pytest.mark.parametrize("printed", [b"", b"lixo", b"[1]", b'{"result": "x"}', b'{"type":"turn.completed","usage":{"input_tokens":"7"}}',
                                     b'{"event":"result","result":{"usage":{"input_tokens":0,"output_tokens":0}}}', b"\xff\xfe"])
def test_a_program_that_does_not_tell_is_never_guessed(command, printed):
    assert conv.read_usage(command, printed) is None


def test_the_reason_of_a_codex_failure_is_found_among_the_events():
    out = (b'{"type":"thread.started","thread_id":"t"}\n{"type":"error","message":"reconectando"}\n'
           b'{"type":"turn.failed","error":{"message":"limite do plano"}}\n')
    assert conv._failure_detail("codex", out, b"Warning: isto nao importa") == "limite do plano"
    assert conv._failure_detail("codex", b"", b"Error: Not logged in") == "Error: Not logged in"


def test_numbers_are_easy_to_read():
    assert [tokens(n) for n in (0, 850, 1000, 84_230, 999_960, 1_340_000, 2_000_000)] == [
        "0", "850", "1 mil", "84,2 mil", "1 milhão", "1,3 milhão", "2 milhões"]
    assert account([]) is None


# ----- in a demand -----

def test_the_delivery_shows_what_was_spent(tmp_path):
    bench = _finished(tmp_path)
    usage = bench.s["final"]["usage"]
    assert commands(bench) == ["claude", "codex", "claude", "agy"]
    assert usage["total"] == "29,2 mil"                          # 1200 + 6500 + 1200 + 20300
    assert usage["byIa"] == [{"name": "Gemini", "tokens": "20,3 mil"}, {"name": "ChatGPT", "tokens": "6,5 mil"},
                             {"name": "Claude", "tokens": "2,4 mil"}]
    assert "Lidos 27 mil, dos quais 8,8 mil reaproveitados · escritos 2,2 mil" == usage["notes"]
    assert [step["label"] for step in usage["steps"]] == ["Plano", "Etapa 1", "Etapa 2", "Discussão · rodada 1"]
    assert usage["canAdvise"] and not usage["advice"]
    assert bench.bridge.summary()["usage"] == "Gasto: 29,2 mil tokens (Gemini 20,3 mil, ChatGPT 6,5 mil, Claude 2,4 mil)."


def test_what_is_not_known_or_was_lost_is_told(tmp_path):
    first = []

    def answer(command, prompt):
        if "Você é o CEO" in prompt and not first:
            first.append(1)
            return "um plano sem formato"
        return answers(command, prompt)
    bench = _finished(tmp_path, answer, {"claude": (1000, 0, 200)})
    usage = bench.s["final"]["usage"]
    assert usage["total"] == "3,6 mil" and usage["steps"][0]["failed"] and usage["steps"][2]["tokens"] == "não informado"
    assert "1,2 mil em respostas que se perderam" in usage["notes"] and "2 respostas ficaram fora da conta" in usage["notes"]
    nothing = _finished(tmp_path / "b" if (tmp_path / "b").mkdir() is None else tmp_path, usage={})
    assert nothing.s["final"]["usage"] is None and "Não há gasto" in nothing.bridge.optimize()


def test_the_ceo_is_asked_how_to_save_only_when_the_user_wants(tmp_path):
    bench = _finished(tmp_path)
    asked = len(bench.ai.asked)
    bench.ai.hold = True
    assert bench.bridge.optimize() == "" and "já está" in bench.bridge.optimize()
    pump()
    command, prompt = bench.ai.asked[-1]
    assert command == "claude" and len(bench.ai.asked) == asked + 1
    assert "Um post sobre pão" in prompt and "Etapa 1, ChatGPT: leu 5000 (reaproveitados 0), escreveu 1500" in prompt
    assert "feito por" not in prompt and "organização" not in prompt      # neither the delivery nor the memory goes again
    assert bench.s["final"]["usage"]["advising"]
    bench.ai.turns[-1].finish()
    usage = bench.s["final"]["usage"]
    assert usage["advice"] == "Vale a pena: peça um texto menor." and usage["adviceCost"] == "1,2 mil"
    assert usage["total"] == "29,2 mil" and len(usage["steps"]) == 4          # the question is not part of the demand
    bench.bridge.useLeanRequest()
    assert app().clipboard().text() == "Post de até 600 caracteres."
    other = bench.new_bridge()                                                 # and it is all in the history
    other.openDemand(bench.bridge.demand_id)
    assert other.state["final"]["usage"]["advice"] == usage["advice"] and other.state["final"]["usage"]["total"] == "29,2 mil"


def test_an_analysis_that_fails_or_is_left_behind(tmp_path):
    def answer(command, prompt):
        if "gastar menos tokens" in prompt:
            raise RuntimeError("limite do plano")
        return standard(command, prompt)
    bench = _finished(tmp_path, answer)
    told = []
    bench.bridge.adviceReady.connect(lambda *said: told.append(said))
    bench.bridge.optimize()
    pump()
    assert "limite do plano" in bench.s["final"]["usage"]["problem"] and told[-1][0] == ""
    bench.ai.service.refresh()
    bench.ai.hold = True
    assert bench.bridge.optimize() == ""
    bench.bridge.reset()
    assert bench.ai.stopped == 1 and "saiu da tela" in told[-1][1]


def test_older_demands_open_without_the_numbers(tmp_path):
    bench = _finished(tmp_path)
    path = tmp_path / "demandas" / bench.bridge.demand_id / "demanda.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["session"]["spent"], data["session"]["advice"]
    path.write_text(json.dumps(data), encoding="utf-8")
    other = bench.new_bridge()
    other.openDemand(bench.bridge.demand_id)
    assert other.state["stage"] == "final" and other.state["final"]["usage"] is None


def test_advice_out_of_the_format_is_still_shown():
    assert parse_advice("Só texto.") == ("Só texto.", "") and parse_advice('{"analise": "a", "pedido": 3}') == ("a", "")


# ----- by the assistant -----

@pytest.mark.parametrize("text, action", [
    ("Como otimizar?", Action.OPTIMIZE), ("gostaria de saber como otimizar", Action.OPTIMIZE),
    ("como posso gastar menos tokens?", Action.OPTIMIZE), ("otimize o gasto", Action.OPTIMIZE),
    ("quanto gastou a demanda?", Action.USAGE), ("quantos tokens gastou?", Action.USAGE), ("mostre o gasto de tokens", Action.USAGE)])
def test_the_words_for_it(text, action):
    assert parse(text).action is action


@pytest.mark.parametrize("text", ["como otimizar a entrega dos pães?", "quanto custou a reforma?", "como economizar água"])
def test_other_subjects_are_for_an_ia(text):
    assert parse(text) is None


def test_the_assistant_tells_the_spending_and_brings_the_advice(tmp_path):
    from PySide6.QtTest import QTest
    from tests.test_window_v1 import Bench as Window
    b = Window(tmp_path)
    w, standard_answer = b.window, b.ai.answer
    b.ai.usage = dict(USAGE)
    b.ai.answer = lambda command, prompt: ADVICE if "gastar menos tokens" in prompt else standard_answer(command, prompt)
    b.type(w.home, "assistantInput", "crie uma demanda para escrever um post")
    for _ in range(50):
        QTest.qWait(100)
        if "Gasto:" in w.assistant.messages[-1]["text"]:
            break
    assert "Gasto:" in w.assistant.messages[-1]["text"] and w.assistant.messages[-1]["optimize"]
    b.click(w.home, "optimizeAnswer")
    assert w.assistant.messages[-1]["text"] == "Vale a pena: peça um texto menor." and w.assistant.messages[-1]["author"] == "CEO"
    assert not any(message["optimize"] for message in w.assistant.messages)
    w.assistant.send("quanto gastou a demanda?")
    assert w.assistant.messages[-1]["text"].startswith("Gasto: ")
    w.show_page("flow")
    pump()
    b.item(w.flow_page, "postPreview")                           # the delivery comes first
    b.click(w.flow_page, "spendingTab")
    assert b.item(w.flow_page, "adviceText").property("text") == "Vale a pena: peça um texto menor."
    b.click(w.flow_page, "textTab")
    b.item(w.flow_page, "finalText")
    w.close()


def test_the_button_of_the_delivery_asks_the_ceo(tmp_path):
    from tests.test_window_v1 import Bench as Window
    b = Window(tmp_path)
    w, standard_answer = b.window, b.ai.answer
    b.ai.usage = dict(USAGE)
    b.ai.answer = lambda command, prompt: ADVICE if "gastar menos tokens" in prompt else standard_answer(command, prompt)
    w._start_demand("um post")
    pump()
    w.show_page("flow")
    pump()
    b.click(w.flow_page, "optimizeButton")
    assert b.item(w.flow_page, "adviceText").property("text") == "Vale a pena: peça um texto menor."
    b.click(w.flow_page, "useLeanButton")
    assert app().clipboard().text() == "Post de até 600 caracteres."
    w.close()
