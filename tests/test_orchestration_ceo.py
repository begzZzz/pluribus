import pytest

from pluribus.orchestration import (
    AreaLevel, BrainEntry, BrainIndex, DemandSession, Phase, SessionError, build_team, ceo_options,
    describe_plan, parse_plan, resolve_ceo,
)
from pluribus.settings import SettingsStore, UserSettings

PLATFORMS = (("chatgpt", "ChatGPT"), ("gemini", "Gemini"), ("claude", "Claude"), ("muse", "Muse"))
TEAM = dict(PLATFORMS)
INDEX = BrainIndex((
    BrainEntry("Projetos/post.md", "Projetos", "Ideia do post", AreaLevel.FREE),
    BrainEntry("Estilo/guia.md", "Estilo", "Guia de estilo", AreaLevel.CONFIRM),
))

# A realistic chat answer: prose around the block, display names instead of ids,
# a trailing comma, Windows line endings.
CHAT_ANSWER = (
    "Ótima demanda! Pensei no seguinte fluxo:\r\n\r\n"
    "1. O Gemini analisa o tema.\r\n2. O Claude faz a leitura crítica.\r\n\r\n"
    "```json\r\n"
    "{\r\n"
    '  "pluribus_plano": 1,\r\n'
    '  "resumo": "Post de Blog sobre organização.",\r\n'
    '  "etapas": [\r\n'
    '    {"id": "e1", "ia": "Gemini", "tipo": "producao", "tarefa": "Analisar o tema",'
    ' "arquivos": ["Projetos/post.md"], "usa": []},\r\n'
    '    {"id": "e2", "ia": "imagem-gemini", "tipo": "imagem", "tarefa": "Gerar a imagem", "usa": ["e1"]},\r\n'
    "  ],\r\n"
    '  "revisores": ["ChatGPT", "claude"],\r\n'
    "}\r\n"
    "```\r\n"
    "Se quiser, posso ajustar."
)


def test_team_only_includes_platforms_with_permitted_delivery():
    team = build_team(PLATFORMS + (("copilot", "Copilot"), ("chatgpt", "Duplicado")))
    assert team == TEAM


def test_ceo_options_put_recommendations_first_without_choosing():
    options = ceo_options(TEAM)
    assert [(o.platform_id, o.recommended) for o in options] == [
        ("chatgpt", True), ("claude", True), ("gemini", False), ("muse", False)]
    assert all(o.reason for o in options if o.recommended)
    assert [o.platform_id for o in ceo_options({"gemini": "Gemini"})] == ["gemini"]


def test_saved_ceo_is_never_replaced_silently():
    assert resolve_ceo(None, TEAM).platform_id is None
    assert resolve_ceo("claude", TEAM).platform_id == "claude"
    gone = resolve_ceo("claude", {"chatgpt": "ChatGPT"})
    assert gone.platform_id is None and gone.problem


def test_ceo_choice_is_saved(tmp_path):
    store = SettingsStore(tmp_path / "settings.json")
    store.save(UserSettings(ceo_platform="chatgpt"))
    assert store.load().settings.ceo_platform == "chatgpt"
    with pytest.raises(ValueError):
        UserSettings(ceo_platform="  ")


def test_realistic_answer_is_read_and_names_are_resolved():
    fixed = CHAT_ANSWER.replace('"imagem-gemini"', '"Gemini"')
    parsed = parse_plan(fixed, TEAM, INDEX)
    assert parsed.ok, parsed.errors
    assert [step.platform_id for step in parsed.plan.steps] == ["gemini", "gemini"]
    assert parsed.plan.steps[1].kind.value == "imagem"
    assert parsed.plan.reviewers == ("chatgpt", "claude")


def test_unknown_ia_still_rejects_the_plan():
    parsed = parse_plan(CHAT_ANSWER, TEAM, INDEX)
    assert not parsed.ok and any("imagem-gemini" in error for error in parsed.errors)


def _release(session, package):
    session.approve(package.package_id)
    session.release(package.package_id)


def test_unusable_plan_leads_to_a_short_correction_request():
    session = DemandSession("Post sobre organização", TEAM, "chatgpt", INDEX, lambda path: "x")
    first = session.request_plan()
    assert "ÍNDICE DA MEMÓRIA" in first.text
    _release(session, first)
    session.submit_plan(first.package_id, CHAT_ANSWER)
    correction = session.request_plan()
    assert "imagem-gemini" in correction.text and "ÍNDICE DA MEMÓRIA" not in correction.text
    _release(session, correction)
    session.submit_plan(correction.package_id, CHAT_ANSWER.replace('"imagem-gemini"', '"Gemini"'))
    assert session.phase is Phase.PLAN_REVIEW


def test_fresh_request_resends_the_full_prompt():
    session = DemandSession("Post", TEAM, "chatgpt", INDEX, lambda path: "x")
    first = session.request_plan()
    _release(session, first)
    session.submit_plan(first.package_id, "sem plano")
    correction = session.request_plan()
    fresh = session.request_plan(fresh=True)
    assert fresh.package_id != correction.package_id and "ÍNDICE DA MEMÓRIA" in fresh.text
    with pytest.raises(SessionError):  # the replaced request can no longer be approved or answered
        session.approve(correction.package_id)


def test_ceo_can_be_changed_only_before_a_plan_is_accepted():
    session = DemandSession("Post", TEAM, "chatgpt", INDEX, lambda path: "x")
    old = session.request_plan()
    _release(session, old)
    session.change_ceo("claude")
    with pytest.raises(SessionError):
        session.submit_plan(old.package_id, CHAT_ANSWER)  # the old CEO's request is closed
    new = session.request_plan()
    assert new.platform_id == "claude" and "Você é Claude" in new.text
    with pytest.raises(ValueError):
        session.change_ceo("copilot")
    _release(session, new)
    session.submit_plan(new.package_id, CHAT_ANSWER.replace('"imagem-gemini"', '"Gemini"'))
    with pytest.raises(SessionError):
        session.change_ceo("chatgpt")


def test_plan_description_for_the_screen():
    session = DemandSession("Post", TEAM, "chatgpt", INDEX, lambda path: "x")
    package = session.request_plan()
    _release(session, package)
    answer = CHAT_ANSWER.replace('"imagem-gemini"', '"Claude"').replace(
        '"usa": ["e1"]}', '"usa": ["e1"], "arquivos": ["Estilo/guia.md", "Trabalho/sigilo.md"]}')
    session.submit_plan(package.package_id, answer)
    view = describe_plan(session)
    assert view["ceo"] == "ChatGPT" and view["reviewers"] == ["ChatGPT", "Claude"]
    first, second = view["steps"]
    assert first["ia"] == "Gemini" and first["files"][0]["status"] == "incluido"
    assert second["kind"] == "Imagem" and second["uses"] == ["Etapa 1 (Gemini)"] and second["isFinal"]
    assert second["files"] == [{"path": "Estilo/guia.md", "title": "Guia de estilo", "area": "Estilo",
                                "level": "Com confirmação", "status": "aguardando"}]
    assert view["pendingConfirmations"] == 1 and not view["canStart"]
    assert any("Trabalho/sigilo.md" in warning for warning in view["warnings"])
    session.confirm_file("e2", "Estilo/guia.md")
    assert describe_plan(session)["canStart"]
