"""1.0: relevance search with privacy levels, and "Salvar no cérebro" with undo and backups."""
from datetime import datetime
from pathlib import Path

import pytest

from pluribus.memory import MemoryService
from pluribus.memory.keeper import (
    INDEX_SECTION, BrainKeeper, KeeperError, NeedsAcknowledgement, Suggestion, classification_prompt, parse_suggestion,
)
from pluribus.memory.retrieval import context_for, search_local, sections, terms
from pluribus.memory.service import ENTRY_FILE, PRIMARY_CONTEXT, THEME_FOLDERS
from pluribus.orchestration.brain import AreaLevel, build_brain_index

WHEN = datetime(2026, 12, 23, 9, 30)
FREE, CONFIRM = AreaLevel.FREE, AreaLevel.CONFIRM


def _brain(root: Path) -> MemoryService:
    for folder in THEME_FOLDERS:
        (root / folder).mkdir(parents=True)
    files = {
        ENTRY_FILE: "# Cérebro\n\nAtualizado em: 16 de dezembro de 2026\n\n## Mapa\n\n- pastas\n",
        PRIMARY_CONTEXT: "# Contexto\n\nTrabalha com um café no centro.\n",
        "02-Trabalho/cardapio-sazonal.md": "# Método de cardápio sazonal\n\nAtualizado em: 16 de dezembro de 2026\n\n"
                                        "## Análise\n\nVerificar fornecedores, embalagens, calendário e horário da cafeteria.\n",
        "03-Projetos/blog.md": "# Projeto Blog\n\nDois posts por semana, com foto de visita.\n",
        "03-Projetos/jardinagem.md": "# Projeto Jardinagem\n\nPlanta de produção de mudas na varanda.\n",
        "04-Pessoal/interesses.md": "# Interesses\n\nJogos e corrida.\n",
        "05-Decisoes/dez.md": "# Decisões\n\nNada sem aprovação.\n",
    }
    for name, text in files.items():
        (root / name).write_text(text, encoding="utf-8")
    return MemoryService(root)


def _keeper(tmp_path):
    memory = _brain(tmp_path / "cerebro")
    return memory, BrainKeeper(memory, tmp_path / "backups")


def _snapshot(root: Path):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


# ----- search ------------------------------------------------------------------------------------

def test_terms_ignore_accents_plurals_and_filler():
    assert terms("As decisões do cardápio") == ["decisao", "cardapio"]
    assert sections("# T\nabertura\n## A\num\n```\n## não é seção\n```\n")[1][0] == "A"


def test_context_respects_the_levels(tmp_path):
    memory = _brain(tmp_path)
    opened = []
    original = memory.read
    memory.read = lambda path: opened.append(path) or original(path)
    levels = {"02-Trabalho": CONFIRM, "03-Projetos": FREE}
    context = context_for(memory, levels, "cardápio sazonal e posts do Blog")
    assert context.files == ("03-Projetos/blog.md",)
    assert context.needs_confirmation == ("02-Trabalho/cardapio-sazonal.md",)
    assert not any(path.startswith(("01-", "04-", "05-")) for path in opened)   # never even read
    allowed = context_for(memory, levels, "cardápio sazonal", confirmed={"02-Trabalho/cardapio-sazonal.md"})
    assert allowed.files[0] == "02-Trabalho/cardapio-sazonal.md" and "calendário" in allowed.to_prompt()
    assert context_for(memory, {}, "cardápio sazonal").passages == ()


def test_primary_context_goes_along_only_when_its_area_is_free(tmp_path):
    memory = _brain(tmp_path)
    assert context_for(memory, {"01-Perfil": FREE}, "olá").files == (PRIMARY_CONTEXT,)
    assert context_for(memory, {"01-Perfil": CONFIRM}, "olá").files == ()


def test_local_search_sees_everything(tmp_path):
    assert search_local(_brain(tmp_path), "corrida")[0].path == "04-Pessoal/interesses.md"
    assert search_local(_brain(tmp_path / "x"), "zzz") == ()


# ----- saving --------------------------------------------------------------------------------------

def test_related_text_is_added_to_the_existing_document(tmp_path):
    memory, keeper = _keeper(tmp_path)
    path = memory.root / "02-Trabalho/cardapio-sazonal.md"
    before = path.read_text(encoding="utf-8")
    plan = keeper.plan("Checklist do cardápio sazonal: fornecedores, embalagens e horário da cafeteria.", "Claude", WHEN)
    assert plan.path == "02-Trabalho/cardapio-sazonal.md" and not plan.creates
    result = keeper.save(plan, WHEN)
    after = path.read_text(encoding="utf-8")
    assert after.startswith(before.replace("16 de dezembro", "23 de dezembro").rstrip())   # nothing lost
    assert "(23/12/2026)" in after and "Origem: Claude, pelo Pluribus." in after
    assert keeper.undo(result.save_id) == plan.path
    assert path.read_text(encoding="utf-8") == before


def test_same_content_is_not_added_twice(tmp_path):
    memory, keeper = _keeper(tmp_path)
    text = "Checklist do cardápio sazonal: fornecedores, embalagens e horário da cafeteria."
    keeper.save(keeper.plan(text, "Claude", WHEN), WHEN)
    before = _snapshot(memory.root)
    assert keeper.save(keeper.plan(text, "Gemini", WHEN), WHEN).unchanged
    assert _snapshot(memory.root) == before


def test_new_subject_with_a_suggested_area_creates_a_document_and_updates_the_index(tmp_path):
    memory, keeper = _keeper(tmp_path)
    before = _snapshot(memory.root)
    hint = Suggestion("Curso de fotografia", "Projetos", "caminho/inventado.md")
    result = keeper.save(keeper.plan("Escolher curso de fotografia.", "ChatGPT", WHEN, hint), WHEN)
    assert result.created and result.path == "03-Projetos/curso-de-fotografia.md"
    index = (memory.root / ENTRY_FILE).read_text(encoding="utf-8")
    assert INDEX_SECTION in index and "[[03-Projetos/curso-de-fotografia|Curso de fotografia]]" in index
    assert "Atualizado em: 23 de dezembro de 2026" in index and "- pastas" in index
    second = keeper.save(keeper.plan("Outro tema, robótica.", "X", WHEN, Suggestion("Robótica", "03-Projetos")), WHEN)
    index = (memory.root / ENTRY_FILE).read_text(encoding="utf-8")
    assert index.count(INDEX_SECTION) == 1 and index.count("[[03-Projetos/") == 2
    with pytest.raises(KeeperError, match="editado depois"):
        keeper.undo(result.save_id)           # the index changed since: refuse instead of losing the second
    keeper.undo(second.save_id)
    keeper.undo(result.save_id)
    assert _snapshot(memory.root) == before


def test_personal_facts_decisions_and_unknown_subjects_go_to_the_inbox(tmp_path):
    _, keeper = _keeper(tmp_path)
    for text, hint in (("Decidi mudar de banco.", Suggestion("Banco", personal=True)),
                       ("Regra nova.", Suggestion("Regra", "08-Regras")),
                       ("Xilofone azul.", None)):
        plan = keeper.plan(text, "Claude", WHEN, hint)
        assert plan.path.startswith("06-Inbox/pluribus-2026-12-23-") and plan.creates
    # even if an IA points at a protected document
    plan = keeper.plan("Xilofone azul.", "Claude", WHEN, Suggestion("X", path=PRIMARY_CONTEXT))
    assert plan.path.startswith("06-Inbox/")


def test_sensitive_text_needs_a_second_click(tmp_path):
    memory, keeper = _keeper(tmp_path)
    before = _snapshot(memory.root)
    plan = keeper.plan("Cardápio sazonal de R$ 350.000,00 com embalagens e fornecedores.", "Claude", WHEN)
    with pytest.raises(NeedsAcknowledgement):
        keeper.save(plan, WHEN)
    assert _snapshot(memory.root) == before
    assert keeper.save(plan, WHEN, acknowledge_sensitive=True).save_id


def test_an_edit_made_meanwhile_is_never_overwritten(tmp_path):
    memory, keeper = _keeper(tmp_path)
    plan = keeper.plan("Cardápio sazonal: fornecedores, embalagens, calendário.", "Claude", WHEN)
    (memory.root / plan.path).write_text("editado", encoding="utf-8")
    with pytest.raises(KeeperError):
        keeper.save(plan, WHEN)
    assert (memory.root / plan.path).read_text(encoding="utf-8") == "editado"


def test_failure_in_the_middle_puts_everything_back(tmp_path, monkeypatch):
    memory, keeper = _keeper(tmp_path)
    before = _snapshot(memory.root)
    import pluribus.memory.keeper as module
    real = module._write_atomic

    def fails_on_index(target, data):
        if target.name == ENTRY_FILE:
            raise OSError("disco cheio")
        real(target, data)
    monkeypatch.setattr(module, "_write_atomic", fails_on_index)
    with pytest.raises(KeeperError, match="ficou como estava"):
        keeper.save(keeper.plan("Curso.", "X", WHEN, Suggestion("Curso", "Projetos")), WHEN)
    assert _snapshot(memory.root) == before


def test_full_backup_once_a_day_and_restore_to_an_empty_folder(tmp_path):
    memory, keeper = _keeper(tmp_path)
    before = _snapshot(memory.root)
    keeper.save(keeper.plan("Cardápio sazonal: embalagens e fornecedores.", "C", WHEN), WHEN)
    keeper.save(keeper.plan("Blog: posts com foto por semana.", "C", WHEN), WHEN)
    assert len(keeper.full_backups()) == 1
    count = keeper.restore_to(keeper.full_backups()[0], tmp_path / "recuperado")
    assert _snapshot(tmp_path / "recuperado") == before and count == len(before)
    with pytest.raises(KeeperError):
        keeper.restore_to(keeper.full_backups()[0], memory.root)


def test_windows_line_endings_are_kept(tmp_path):
    memory, keeper = _keeper(tmp_path)
    path = memory.root / "02-Trabalho/cardapio-sazonal.md"
    path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    keeper.save(keeper.plan("Cardápio sazonal: fornecedores, embalagens, calendário.", "C", WHEN), WHEN)
    raw = path.read_bytes()
    assert raw.count(b"\n") == raw.count(b"\r\n") and "Atualizado em: 23 de dezembro de 2026\r\n".encode() in raw


def test_classification_prompt_never_names_private_files(tmp_path):
    memory = _brain(tmp_path)
    prompt = classification_prompt("texto", build_brain_index(memory, {"03-Projetos": FREE}))
    assert "blog.md" in prompt and "cardapio-sazonal" not in prompt and "Decis" not in prompt
    hint = parse_suggestion('```json\n{"titulo": "T", "area": "Projetos", "arquivo": "", "pessoal": true}\n```')
    assert hint == Suggestion("T", "Projetos", "", True) and parse_suggestion("nada") is None
