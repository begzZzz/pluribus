"""0.6e: answers of steps and revisions in a JSON block, turned back into plain text."""
import json

import pytest

from pluribus.orchestration import AreaLevel, BrainEntry, BrainIndex, DemandSession
from pluribus.orchestration.answer import PROBLEM_BROKEN, PROBLEM_NO_BLOCK, parse_answer
from pluribus.orchestration.session import IMAGE_PLACEHOLDER, SessionError

POST = "Uma inteligência transforma.\n\nVárias colaboram. \"Aspas\" e emoji 🚀\n\n#IA"


def test_block_copied_with_its_own_button_becomes_plain_text():
    copied = json.dumps({"entrega": POST, "observacoes": "Tom direto."}, ensure_ascii=False, indent=2)
    parsed = parse_answer(copied)
    assert parsed.text == POST and parsed.notes == "Tom direto." and parsed.problem == ""


def test_block_inside_the_whole_answer():
    answer = "Claro! Segue:\n```json\n" + json.dumps({"entrega": POST}) + "\n```\nQualquer coisa, avise."
    assert parse_answer(answer).text == POST


def test_real_line_breaks_inside_the_string_are_accepted():
    answer = '{"entrega": "linha 1\nlinha 2", "observacoes": ["a", "b"]}'
    parsed = parse_answer(answer)
    assert parsed.text == "linha 1\nlinha 2" and parsed.notes == "- a\n- b" and not parsed.problem


def test_broken_json_still_gives_the_text():
    answer = '```json\n{"entrega": "Ele disse "oi"\\ntudo bem", "observacoes": "x"}\n```'
    parsed = parse_answer(answer)
    assert parsed.text == 'Ele disse "oi"\ntudo bem' and parsed.problem == PROBLEM_BROKEN


def test_answer_without_block_is_used_as_it_came():
    parsed = parse_answer("Só um texto comum.")
    assert parsed.text == "Só um texto comum." and parsed.problem == PROBLEM_NO_BLOCK


def test_other_json_is_not_mistaken_for_the_delivery():
    parsed = parse_answer('{"voto": "aprovar"}')
    assert parsed.problem == PROBLEM_NO_BLOCK


TEAM = {"chatgpt": "ChatGPT", "gemini": "Gemini", "claude": "Claude"}
INDEX = BrainIndex((BrainEntry("Projetos/post.md", "Projetos", "Ideia", AreaLevel.FREE),))


def _session(steps):
    session = DemandSession("Post", TEAM, "chatgpt", INDEX, lambda path: "x")

    def answer(package, text, submit, **extra):
        session.approve(package.package_id)
        session.release(package.package_id)
        return submit(package.package_id, text, **extra)
    plan = {"resumo": "r", "etapas": steps, "revisores": ["claude"]}
    answer(session.request_plan(), "```json\n" + json.dumps(plan) + "\n```", session.submit_plan)
    session.start_execution()
    return session, answer


def test_steps_ask_for_the_block_and_pass_plain_text_on():
    session, answer = _session([{"id": "e1", "ia": "Gemini", "tarefa": "Texto"},
                                {"id": "e2", "ia": "Claude", "tarefa": "Revisar", "usa": ["e1"]}])
    first = session.step_package("e1")
    assert '"entrega"' in first.text and '"observacoes"' in first.text
    answer(first, '```json\n{"entrega": "Linha A\\nLinha B", "observacoes": "nota"}\n```', session.submit_step)
    second = session.step_package("e2")
    assert "Linha A\nLinha B" in second.text and '"entrega": "Linha A' not in second.text
    assert session.board[-1].notes == "nota"


def test_image_steps_ask_for_the_image_not_a_block():
    session, _ = _session([{"id": "e1", "ia": "Gemini", "tipo": "imagem", "tarefa": "Arte"}])
    text = session.step_package("e1").text
    assert "Gere a imagem" in text and '"entrega"' not in text


def test_revision_answer_is_read_from_the_block():
    session, answer = _session([{"id": "e1", "ia": "Gemini", "tarefa": "Texto"}])
    answer(session.step_package("e1"), '{"entrega": "v1"}', session.submit_step)
    answer(session.review_packages()[0], '{"voto": "ajustar", "criticas": ["c"]}', session.submit_review)
    revision = session.revision_package()
    assert '"entrega"' in revision.text
    answer(revision, '{"entrega": "v2", "observacoes": "mudei o CTA"}', session.submit_revision)
    assert session.artifact == "v2" and session.board[-1].notes == "mudei o CTA"


PNG = b"\x89PNG\r\n\x1a\n" + b"x"


def test_user_can_add_an_image_and_unsent_requests_carry_it():
    session, answer = _session([{"id": "e1", "ia": "Gemini", "tarefa": "Texto"}])
    with pytest.raises(SessionError):
        session.attach_image(PNG)  # not during execution
    answer(session.step_package("e1"), '{"entrega": "v1"}', session.submit_step)
    before = session.review_packages()[0]
    assert before.images == ()
    image_id = session.attach_image(PNG)
    after = session.review_packages()[0]
    assert after.package_id != before.package_id and after.images == (image_id,)
    assert "adicionada pelo usuário" in after.text
    with pytest.raises(SessionError):
        session.approve(before.package_id)  # the old request can no longer go out
    with pytest.raises(ValueError):
        session.attach_image(b"nao-e-png")
    answer(after, '{"voto": "aprovar"}', session.submit_review)
    assert session.final().images == ((image_id, PNG),)


def test_image_step_with_only_an_image_keeps_the_placeholder():
    session, answer = _session([{"id": "e1", "ia": "Gemini", "tipo": "imagem", "tarefa": "Arte"}])
    answer(session.step_package("e1"), "", session.submit_step, image_png=PNG)
    assert session.step_result("e1") == IMAGE_PLACEHOLDER and session.board[-1].problem == ""
