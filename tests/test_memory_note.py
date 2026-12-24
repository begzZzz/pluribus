"""0.6e: "Guardar no cérebro": the note is drafted, reviewed by the user and written as a NEW Inbox file."""
import json
from datetime import datetime
from pathlib import Path

import pytest

from pluribus.memory import MemoryService
from pluribus.memory.inbox_note import (
    MAX_NOTE_CHARS, NoteRefused, SensitiveNoteNotAcknowledged, planned_name, save_note, slug,
)
from pluribus.orchestration import AreaLevel, BrainEntry, BrainIndex, DemandSession
from pluribus.orchestration.note import compose_note, note_title

WHEN = datetime(2026, 12, 19, 18, 40)
TEAM = {"chatgpt": "ChatGPT", "gemini": "Gemini", "claude": "Claude", "muse": "Muse"}
INDEX = BrainIndex((BrainEntry("Projetos/post.md", "Projetos", "Ideia", AreaLevel.FREE),))


def _memory(root: Path, inbox="Inbox") -> MemoryService:
    (root / "Projetos").mkdir()
    (root / "Projetos" / "post.md").write_text("# Ideia\nx", encoding="utf-8")
    if inbox:
        (root / inbox).mkdir()
    return MemoryService(root, layout="generic")


def _finished_session(revise_first=True) -> DemandSession:
    session = DemandSession("Post de Blog sobre organização\ncom imagem", TEAM, "chatgpt", INDEX,
                            lambda path: "conteúdo")

    def answer(package, text, submit):
        session.approve(package.package_id)
        session.release(package.package_id)
        return submit(package.package_id, text)

    plan = {"resumo": "Texto e revisão.", "etapas": [
        {"id": "e1", "ia": "Gemini", "tarefa": "Escrever o post", "arquivos": ["Projetos/post.md"]}],
        "revisores": ["claude", "chatgpt"]}
    answer(session.request_plan(), "```json\n" + json.dumps(plan) + "\n```", session.submit_plan)
    session.start_execution()
    answer(session.step_package("e1"), '```json\n{"entrega": "Versão 1", "observacoes": "Usei a ideia do post."}\n```',
           session.submit_step)
    if revise_first:
        for review in session.review_packages():
            answer(review, '{"voto": "ajustar", "criticas": ["CTA fraco"], "sugestoes": ["Pergunta no fim"]}',
                   session.submit_review)
        answer(session.revision_package(), '{"entrega": "Versão 2", "observacoes": "CTA reescrito."}',
               session.submit_revision)
    for review in session.review_packages():
        answer(review, '{"voto": "aprovar"}', session.submit_review)
    return session


def test_note_records_the_whole_demand():
    session = _finished_session()
    note = compose_note(session, WHEN)
    assert note.startswith("# Demanda: Post de Blog sobre organização\n")
    for expected in ("- Data: 19/12/2026 18:40", "- CEO: ChatGPT", "consenso do time em 2 rodada(s)", "## Pedido",
                     "Texto e revisão.", "1. Gemini · produção: Escrever o post",
                     "### Etapa 1 · Gemini · produção", "Arquivos da memória usados: Projetos/post.md",
                     "Resultado:\n\nVersão 1", "Observações de Gemini:\n\nUsei a ideia do post.",
                     "### Rodada 1", "Versão em discussão: o resultado da etapa 1.",
                     "- Claude pediu ajustes.\n  - crítica: CTA fraco\n  - sugestão: Pergunta no fim",
                     "Nova versão de Gemini:\n\nVersão 2", "O que mudou, segundo o autor:\n\nCTA reescrito.",
                     "### Rodada 2", "Versão em discussão: a nova versão da rodada 1.", "- Claude aprovou.",
                     "## Encerramento", "## Entrega final\n\nVersão 2", "- [ ] Conferir esta nota"):
        assert expected in note, expected
    assert '"entrega"' not in note  # the blocks became plain text
    assert "conteúdo" not in note  # file contents never go into the note, only their names
    assert "\u2014" not in note  # no em dash
    assert note_title(session) == "Post de Blog sobre organização"


def test_note_records_when_the_user_closed_the_discussion():
    from pluribus.orchestration import Phase
    from pluribus.orchestration.session import SessionError
    session = DemandSession("Post", TEAM, "chatgpt", INDEX, lambda path: "conteúdo")

    def answer(package, text, submit):
        session.approve(package.package_id)
        session.release(package.package_id)
        return submit(package.package_id, text)

    plan = {"resumo": "Texto.", "etapas": [{"id": "e1", "ia": "Gemini", "tarefa": "Escrever"}],
            "revisores": ["claude", "chatgpt"]}
    answer(session.request_plan(), "```json\n" + json.dumps(plan) + "\n```", session.submit_plan)
    session.start_execution()
    answer(session.step_package("e1"), "Versão boa", session.submit_step)
    pending = session.review_packages()
    answer(pending[0], '{"voto": "ajustar", "criticas": ["x"]}', session.submit_review)
    session.close_by_user()
    assert session.phase is Phase.CLOSED_BY_USER and session.final().closed_by_user
    with pytest.raises(SessionError):
        session.submit_review(pending[1].package_id, '{"voto": "aprovar"}')
    assert "você aprovou a versão da rodada 1 e encerrou a discussão" in compose_note(session, WHEN)


def test_note_needs_a_finished_demand():
    session = DemandSession("Post", TEAM, "chatgpt", INDEX, lambda path: "x")
    with pytest.raises(ValueError):
        compose_note(session, WHEN)


def test_note_is_a_new_file_in_the_inbox_and_never_overwrites(tmp_path):
    memory = _memory(tmp_path)
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    first = save_note(memory, "Post de Blog: organização!", "# Nota\ntexto", WHEN)
    assert first.relative_path == "Inbox/pluribus-2026-12-19-1840-post-de-blog-organizacao.md"
    assert (tmp_path / first.relative_path).read_text(encoding="utf-8") == "# Nota\ntexto\n"
    second = save_note(memory, "Post de Blog: organização!", "# Outra", WHEN)
    assert second.relative_path.endswith("organizacao-2.md")
    assert (tmp_path / first.relative_path).read_text(encoding="utf-8") == "# Nota\ntexto\n"
    for path, content in before.items():  # nothing that existed was touched
        assert path.read_bytes() == content
    assert planned_name(memory, "Post", WHEN) == "Inbox/pluribus-2026-12-19-1840-post.md"


PNG = b"\x89PNG\r\n\x1a\n" + b"imagem"


def test_images_kept_in_the_note_are_saved_next_to_it(tmp_path):
    memory = _memory(tmp_path)
    text = "# Nota\n![Imagem 1](pluribus:imagem-1)\nfim"  # image 2 was removed by the user
    saved = save_note(memory, "Post", text, WHEN, images=[PNG, PNG + b"2"])
    stem = "Inbox/pluribus-2026-12-19-1840-post"
    assert saved.relative_path == stem + ".md" and saved.images == (stem + "-imagem-1.png",)
    assert (tmp_path / saved.images[0]).read_bytes() == PNG
    assert not (tmp_path / (stem + "-imagem-2.png")).exists()
    assert "![Imagem 1](pluribus-2026-12-19-1840-post-imagem-1.png)" in (tmp_path / saved.relative_path).read_text(
        encoding="utf-8")
    # a second save never touches the first files: both note and image get a new name
    (tmp_path / "Inbox" / "pluribus-2026-12-19-1840-post-2-imagem-1.png").write_bytes(b"do usuario")
    again = save_note(memory, "Post", text, WHEN, images=[PNG])
    assert again.relative_path == stem + "-3.md"
    assert (tmp_path / "Inbox" / "pluribus-2026-12-19-1840-post-2-imagem-1.png").read_bytes() == b"do usuario"
    assert not (tmp_path / "Inbox" / "pluribus-2026-12-19-1840-post-2.md").exists()


def test_invalid_image_means_nothing_is_written(tmp_path):
    memory = _memory(tmp_path)
    with pytest.raises(NoteRefused):
        save_note(memory, "Post", "![x](pluribus:imagem-1)", WHEN, images=[b"GIF89a"])
    assert list((tmp_path / "Inbox").iterdir()) == []


def test_cerebro_layout_uses_its_numbered_inbox(tmp_path):
    (tmp_path / "06-Inbox").mkdir()
    (tmp_path / "00-Inicio.md").write_text("# Início", encoding="utf-8")
    saved = save_note(MemoryService(tmp_path), "Demanda", "# Nota", WHEN)
    assert saved.relative_path.startswith("06-Inbox/pluribus-")


def test_no_inbox_means_nothing_is_written_and_nothing_is_created(tmp_path):
    memory = _memory(tmp_path, inbox=None)
    assert planned_name(memory, "x", WHEN) is None
    with pytest.raises(NoteRefused):
        save_note(memory, "x", "# Nota", WHEN)
    assert not any(p.name.casefold() == "inbox" for p in tmp_path.iterdir())
    assert sorted(p.name for p in tmp_path.rglob("*.md")) == ["post.md"]


def test_empty_large_or_sensitive_notes_are_refused(tmp_path):
    memory = _memory(tmp_path)
    with pytest.raises(NoteRefused):
        save_note(memory, "x", "   ", WHEN)
    with pytest.raises(NoteRefused):
        save_note(memory, "x", "a" * (MAX_NOTE_CHARS + 1), WHEN)
    with pytest.raises(SensitiveNoteNotAcknowledged):
        save_note(memory, "x", "Contato: fulano@exemplo.com", WHEN)
    assert list((tmp_path / "Inbox").iterdir()) == []
    assert save_note(memory, "x", "Contato: fulano@exemplo.com", WHEN, acknowledge_sensitive=True)


def test_slug_is_safe_for_any_file_system():
    assert slug("../../Cardápio Novo: R$ 10.000?") == "cardapio-novo-r-10-000"
    assert slug("***") == "demanda"


def test_memory_service_itself_still_has_no_write_operation():
    names = {name for name in dir(MemoryService) if not name.startswith("_")}
    assert not any(word in name for name in names for word in ("write", "save", "delete", "create", "move"))
