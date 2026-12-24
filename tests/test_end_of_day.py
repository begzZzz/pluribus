"""1.0: "Resumo do dia" and "Atualizar as IAs": nothing learned is lost, nothing written is replaced."""
import json
from datetime import datetime, timedelta

from pluribus.assistant.chat import Chat, ChatStore, Message
from pluribus.assistant.intents import Action, parse
from pluribus.memory.ia_context import LEARNED, learned, with_learned
from pluribus.memory.keeper import BrainKeeper
from pluribus.memory.retrieval import context_for
from pluribus.orchestration.brain import AreaLevel
from pluribus.orchestration.day import DayLog, clean_digest, day_of, gather, mask, parse_additions, since
from tests.fakes_ai import APPROVE, delivery, plan, pump
from tests.test_brain_keeper import _brain, _snapshot
from tests.test_window_v1 import Bench

DIGEST = "Aqui está:\n\n## O que foi feito\n\n- Site da cafeteria.\n\n## O que aprendemos\n\n- Foto antes do texto evita refazer.\n"
NOW = datetime(2026, 12, 24, 0, 45)


def answers(command, prompt):
    if "diário de aprendizado" in prompt:
        return DIGEST
    if "ACRESCENTADO ao contexto" in prompt:
        return json.dumps({"acrescentar": [f"- Regra de {command}: foto antes do texto."]})
    if "Você é o CEO" in prompt:
        return plan([("e1", "chatgpt", "Escreva", [], [])], ["claude"])
    if "Rodada de discussão" in prompt:
        return APPROVE
    return delivery("post pronto") if "Você faz parte" in prompt else f"resposta de {command}"


def _bench(tmp_path):
    b = Bench(tmp_path)
    b.ai.answer = answers
    root = tmp_path / "Cerebro/07-Exportacoes-IA"
    for name in ("claude", "chatgpt", "gemini", "muse"):
        (root / f"{name}.md").write_text(f"# Contexto\n\nAtualizado em: 16 de dezembro de 2026\n\n## Papel\n\nO papel de {name}.\n",
                                         encoding="utf-8")
    b.window._set_brain_open(True) if hasattr(b.window, "_set_brain_open") else None
    from dataclasses import replace
    b.window.settings = replace(b.window.settings, brain_open=True)
    return b


# ----- pieces -------------------------------------------------------------------------------------------

def test_the_day_goes_past_midnight_and_a_forgotten_day_is_not_lost():
    assert day_of(NOW) == datetime(2026, 12, 23) and since(NOW, "") == datetime(2026, 12, 23, 5)
    assert since(NOW, "2026-12-21T22:00:00") == datetime(2026, 12, 21, 22)
    assert since(NOW, "2026-10-01T22:00:00") == NOW - timedelta(days=7)
    assert since(NOW, "2027-01-01T00:00:00") == NOW


def test_lines_are_added_and_nothing_else_changes():
    text = "# C\r\n\r\ntexto\r\n"
    once = with_learned(text, "- a")
    twice = with_learned(once, "- b\n- c")
    assert once == text + f"\r\n{LEARNED}\r\n\r\n- a\r\n" and twice == once + "- b\r\n- c\r\n"
    middle = f"# C\n\n{LEARNED}\n\n- a\n\n## Outra\n\nfim\n"
    assert with_learned(middle, "- b") == f"# C\n\n{LEARNED}\n\n- a\n- b\n\n## Outra\n\nfim\n"
    assert learned(twice, 8) == "- b\n- c" and learned(text) == ""
    assert with_learned(f"# C\n\n{LEARNED}\n", "- a") == f"# C\n\n{LEARNED}\n\n- a\n"


def test_answers_are_read_and_values_hidden():
    assert clean_digest(DIGEST).startswith("## O que foi feito") and clean_digest("não sei") == ""
    assert clean_digest("```markdown\n## A\n\n- b\n```") == "## A\n\n- b"
    assert parse_additions('```json\n{"acrescentar": ["- a\\nb", "", 3, "- a b"]}\n```') == ("a b",)
    assert parse_additions('{"acrescentar": []}') == () and parse_additions("nada") is None
    assert "99999" not in mask("ligue (11) 99999-1234, R$ 90,00") and "[telefone]" in mask("ligue (11) 99999-1234")


def test_the_material_has_the_talks_and_survives_damage(tmp_path):
    log, chats = DayLog(tmp_path / "t"), ChatStore(tmp_path / "c")
    log.add("Claude", "Gemini (Agy)", "qual fonte?", "a de serifa", NOW)
    log.add("Claude", "Gemini (Agy)", "antigo", "x", NOW - timedelta(days=2))
    with open(tmp_path / "t/2026-12-24.jsonl", "a", encoding="utf-8") as file:
        file.write('{"at": "2026-1\n[]\n')
    moment = datetime.now()
    chat = Chat.new(moment - timedelta(days=3)).add(Message("user", "de ontem", at="2020-01-01T00:00:00"))
    chats.save(chat.add(Message("user", "e hoje?", at=moment.isoformat())).add(Message("assistant", "sim", "Claude", at=moment.isoformat()))
               .add(Message("system", "Da Inbox: segredo", at=moment.isoformat())))
    keeper = BrainKeeper(_brain(tmp_path / "b"), tmp_path / "k")
    found = gather(NOW - timedelta(hours=5), None, None, log, keeper, None)
    assert found.talks == 1 and "serifa" in found.text and "antigo" not in found.text
    said = gather(moment - timedelta(hours=1), None, chats, log, keeper, None).text
    assert "e hoje?" in said and "de ontem" not in said and "segredo" not in said
    many = DayLog(tmp_path / "m")
    for number in range(60):
        many.add("Claude", "Gemini", f"pergunta {number} " + "x" * 5_000, "y" * 5_000, NOW + timedelta(seconds=number))
    big = gather(NOW, None, None, many, keeper, None)
    assert len(big.text) < 62_000 and big.left_out and "pergunta 59" in big.text


def test_an_ia_gets_its_own_lessons_and_not_the_files_of_the_others(tmp_path):
    memory = _brain(tmp_path)
    for name in ("claude", "gemini"):
        (tmp_path / f"07-Exportacoes-IA/{name}.md").write_text(f"# C\n\n{LEARNED}\n\n- lição de {name}\n", encoding="utf-8")
    levels = {"07-Exportacoes-IA": AreaLevel.FREE}
    text = context_for(memory, levels, "qualquer assunto", ia="claude").to_prompt()
    assert "lição de claude" in text and "lição de gemini" not in text
    assert "lição" not in context_for(memory, {}, "qualquer assunto", ia="claude").to_prompt()


def test_said_to_the_assistant():
    for text in ("faça o resumo do dia", "resumo do dia", "Fechar o dia"):
        assert parse(text).action is Action.DAY, text
    for text in ("atualize as IAs", "atualize o contexto das IAs", "atualizar as ias com o resumo do dia"):
        assert parse(text).action is Action.TEACH, text


# ----- the two buttons, as the user does -------------------------------------------------------------------

def test_from_the_day_to_the_context_of_each_ia_and_back(tmp_path):
    b = _bench(tmp_path)
    w, day, brain = b.window, b.window.day, tmp_path / "Cerebro"
    w._start_demand("um post, telefone (11) 99999-1234")
    w.flow_bridge.approveAndSend(True)
    pump(200)
    assert w.flow_bridge.finished
    before = _snapshot(brain)
    b.click(w.home, "digestButton")
    pump()
    asked = b.ai.asked[-1][1]
    assert "um post" in asked and "99999" not in asked
    assert day.state["stage"] == "review" and _snapshot(brain) == before        # nothing written yet
    b.type(w.home, "dayText", "minha linha ", enter=False)      # the real field, with the real keyboard
    b.click(w.home, "daySave")
    diary = next((brain / "09-Diario").glob("*.md")).read_text(encoding="utf-8")
    assert "Foto antes do texto" in diary and "minha linha" in diary and "Aqui está" not in diary
    b.click(w.home, "dayTeachNow")
    pump()
    ias = {ia["id"]: ia for ia in day.state["ias"]}
    assert set(ias) == {"claude", "chatgpt", "gemini"}       # Muse does not answer from here: nobody waits for it
    b.type(w.home, "lines-claude", "digitado ", enter=False)
    b.click(w.home, "use-gemini")
    assert not next(ia for ia in day.state["ias"] if ia["id"] == "gemini")["use"]
    kept = _snapshot(brain)
    b.click(w.home, "daySaveLessons")
    after = _snapshot(brain)
    changed = {path for path in after if after[path] != kept.get(path)}
    assert changed == {f"07-Exportacoes-IA/{name}.md" for name in ("claude", "chatgpt")}
    claude = after["07-Exportacoes-IA/claude.md"].decode()
    assert "O papel de claude." in claude and "Regra de" in claude and "digitado" in claude
    assert day.state["waiting"] == 0
    # It is used at once: in the next demand, and by the assistant.
    assert "Regra de codex" in w._lessons_of("chatgpt") and "Regra de" not in w._lessons_of("gemini")
    w.flow_bridge.reset()
    w._start_demand("outro post")
    pump(200)
    assert any("Regra de codex" in prompt and "Você faz parte" in prompt for command, prompt in b.ai.asked if command == "codex")
    w._undo_brain(next(c["id"] for c in w.keeper().changes() if c["title"] == "Contexto das IAs"))
    assert _snapshot(brain) == kept and day.state["waiting"] == 1
    w.close()


def test_a_second_summary_goes_below_and_a_draft_survives_closing(tmp_path):
    b = _bench(tmp_path)
    w = b.window
    w.day_log.add("Claude", "Gemini", "oi", "olá", datetime.now())
    w.day.digest()
    pump()
    w.close()
    w = b.window = b.open()
    assert w.day.state["stage"] == "review" and not w.day.state["open"] and "cafeteria" in w.day.state["text"]
    w.day.digest()
    w.day.saveDigest()
    first = next((tmp_path / "Cerebro/09-Diario").glob("*.md")).read_text(encoding="utf-8")
    w.day.hide()
    w.day.digest()
    assert w.day.state["stage"] in ("nothing", "writing")      # the talk is of the same second
    w.day.cancel()
    w.day_log.add("Claude", "Gemini", "de novo", "sim", datetime.now() + timedelta(seconds=2))
    w.day.digest()
    pump()
    w.day.saveDigest()
    files = list((tmp_path / "Cerebro/09-Diario").glob("*.md"))
    assert len(files) == 1
    text = files[0].read_text(encoding="utf-8")
    assert text.startswith(first.rstrip()) and "## Mais tarde" in text and "### O que aprendemos" in text
    w.close()


def test_one_ia_failing_does_not_stop_the_others(tmp_path):
    b = _bench(tmp_path)
    w = b.window

    def answer(command, prompt):
        if command == "claude":
            raise RuntimeError("limite do plano")
        return answers(command, prompt)
    b.ai.answer = answer
    w.day_log.add("Claude", "Gemini", "oi", "olá", datetime.now())
    w.day.digest()
    pump()
    assert w.day.state["stage"] == "review" and "Claude" not in w.day.state["note"]
    w.day.saveDigest()
    w.day.teach()
    pump(120)
    claude = next(ia for ia in w.day.state["ias"] if ia["id"] == "claude")
    assert claude["state"] == "failed" and "próxima vez" in claude["note"]
    w.day.saveLessons()
    assert "Regra de claude" not in w.keeper().ia_context("claude") and "Regra de codex" in w.keeper().ia_context("chatgpt")
    b.ai.answer, before = answers, len(b.ai.asked)
    w.ai.refresh()
    w.day.hide()
    w.day.teach()
    pump()
    assert [command for command, _ in b.ai.asked[before:]] == ["claude"]     # only who missed it
    w.day.saveLessons()
    assert "Regra de claude" in w.keeper().ia_context("claude") and w.day.state["waiting"] == 0
    w.day.hide()
    w.day_log.add("Claude", "Gemini", "mais", "sim", datetime.now() + timedelta(seconds=2))
    w.day.digest()
    pump()
    w.day.saveDigest()

    def silent(command, prompt):
        raise RuntimeError("sem internet")
    b.ai.answer = silent
    w.day.teach()
    pump(200)
    assert w.day.state["stage"] == "nothing" and w.day.state["error"] and w.day.state["waiting"] == 1
    w.close()


def test_nothing_happened_no_brain_and_a_closed_area(tmp_path):
    b = _bench(tmp_path)
    w = b.window
    w.day.digest()
    assert w.day.state["stage"] == "nothing" and b.ai.asked == []
    w.day.teach()
    assert "já receberam" in w.day.state["note"] and b.ai.asked == []
    w.day_log.add("Claude", "Gemini", "oi", "olá", datetime.now())
    w.day.digest()
    pump()
    w.day.saveDigest()
    from dataclasses import replace
    w.settings = replace(w.settings, brain_open=False)
    asked = len(b.ai.asked)
    w.day.teach()
    assert "Nunca sai do PC" in w.day.state["error"] and len(b.ai.asked) == asked
    w.close()


def test_a_slow_ia_does_not_hold_the_others(tmp_path):
    b = _bench(tmp_path)
    w = b.window
    w.day_log.add("Claude", "Gemini", "oi", "olá", datetime.now())
    w.day.digest()
    pump()
    w.day.saveDigest()
    b.ai.hold = True
    w.day.teach()
    pump(5)
    assert w.day.state["goOn"] == ""
    for turn in b.ai.turns[-3:-1]:
        turn.finish()
    pump(5)
    slow = b.ai.turns[-1].command
    assert w.day.state["stage"] == "asking" and "escrevendo há" in w.day.state["note"] and "pronto" in w.day.state["note"]
    b.click(w.home, "dayGoOn")
    assert w.day.state["stage"] == "additions" and not w.day.working
    w.day.saveLessons()
    assert w.day.state["waiting"] == 1
    b.ai.turns[-1].finish()                 # a late answer changes nothing
    assert slow == "agy" and "Aprendido" not in w.keeper().ia_context("gemini")
    w.day.hide()
    w.day.teach()
    for _ in range(200):                    # and without the click, it gives up by itself
        w.day._tick()
    assert w.day.state["stage"] == "nothing" and w.day.state["waiting"] == 1 and not w.day._clock.isActive()
    w.close()
