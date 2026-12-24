from pathlib import Path

import pytest

from pluribus.memory import MemoryService
from pluribus.memory.service import ENTRY_FILE, PRIMARY_CONTEXT, THEME_FOLDERS


@pytest.fixture
def memory_root(tmp_path: Path) -> Path:
    for folder in THEME_FOLDERS:
        (tmp_path / folder).mkdir()
    (tmp_path / ENTRY_FILE).write_text("Guia da memória", encoding="utf-8")
    (tmp_path / PRIMARY_CONTEXT).write_text("Perfil de referência", encoding="utf-8")
    (tmp_path / "02-Trabalho" / "nota.md").write_text("Método de análise", encoding="utf-8")
    (tmp_path / "06-Inbox" / "pendente.md").write_text("Revisar amanhã", encoding="utf-8")
    return tmp_path


def test_configured_location_and_recognized_structure(memory_root):
    service = MemoryService(memory_root)
    status = service.status()
    assert service.root == memory_root
    assert status.root_exists and status.recognized
    assert status.existing_folders == THEME_FOLDERS
    assert status.entry_exists and status.primary_context_exists
    assert status.inbox_count == 1
    assert status.document_count == 4


def test_incomplete_and_missing_memory_are_reported(tmp_path):
    service = MemoryService(tmp_path / "not-created")
    assert not service.status().root_exists
    service.root.mkdir()
    (service.root / "02-Trabalho").mkdir()  # partial structured template
    status = service.status()
    assert status.layout == "cerebro"
    assert status.root_exists and not status.recognized
    assert len(status.missing_folders) == len(THEME_FOLDERS) - 1
    with pytest.raises(FileNotFoundError):
        service.read("missing.md")


def test_unconfigured_memory_has_no_default_owner_path(monkeypatch):
    monkeypatch.delenv("PLURIBUS_MEMORY_PATH", raising=False)
    service = MemoryService()
    assert not service.configured and service.root is None
    status = service.status()
    assert not status.configured and not status.root_exists and not status.recognized
    assert service.documents() == () and service.areas() == () and service.search("x") == ()
    with pytest.raises(FileNotFoundError):
        service.read("qualquer.md")


def test_environment_variable_still_configures_memory(monkeypatch, memory_root):
    monkeypatch.setenv("PLURIBUS_MEMORY_PATH", str(memory_root))
    assert MemoryService().root == memory_root


def test_generic_memory_uses_folders_as_areas_and_finds_inbox(tmp_path):
    for folder in ("Finanças", "Cardápio Novo", "Inbox", ".oculta"):
        (tmp_path / folder).mkdir()
    (tmp_path / "Finanças" / "orcamento.md").write_text("x", encoding="utf-8")
    (tmp_path / "Finanças" / "metas.md").write_text("x", encoding="utf-8")
    (tmp_path / "Inbox" / "ideia nova.md").write_text("x", encoding="utf-8")
    service = MemoryService(tmp_path)
    status = service.status()
    assert service.layout.name == "generic"
    assert status.recognized and status.missing_folders == ()
    assert not status.primary_context_exists
    areas = {area.label: area.document_count for area in service.areas()}
    assert areas == {"Cardápio Novo": 0, "Finanças": 2}
    assert [doc.relative_path for doc in service.inbox_documents()] == ["Inbox/ideia nova.md"]
    assert status.inbox_count == 1


def test_numbered_inbox_is_detected_in_generic_layout(tmp_path):
    (tmp_path / "09-Inbox").mkdir()
    (tmp_path / "09-Inbox" / "a.md").write_text("x", encoding="utf-8")
    service = MemoryService(tmp_path, layout="generic")
    assert [doc.relative_path for doc in service.inbox_documents()] == ["09-Inbox/a.md"]


def test_structured_template_areas_strip_numbers_and_exclude_inbox(memory_root):
    labels = [area.label for area in MemoryService(memory_root).areas()]
    assert labels == ["Perfil", "Trabalho", "Projetos", "Pessoal", "Decisoes", "Exportacoes IA", "Regras"]


def test_invalid_layout_choice_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        MemoryService(tmp_path, layout="outro")


def test_read_and_case_insensitive_search(memory_root):
    service = MemoryService(memory_root)
    assert service.read("02-Trabalho/nota.md") == "Método de análise"
    assert [doc.relative_path for doc in service.search("MÉTODO")] == ["02-Trabalho/nota.md"]
    assert [doc.relative_path for doc in service.search("amanhã")] == ["06-Inbox/pendente.md"]
    assert service.search("   ") == ()


def test_primary_and_origin_sources_are_labeled(memory_root):
    (memory_root / "01-Perfil" / "contexto-mestre-muse.md").write_text("Origem", encoding="utf-8")
    (memory_root / "01-Perfil" / "perfil-mestre.md").write_text("Origem", encoding="utf-8")
    docs = {doc.relative_path: doc for doc in MemoryService(memory_root).documents()}
    assert docs[PRIMARY_CONTEXT].is_primary_context
    assert docs["01-Perfil/contexto-mestre-muse.md"].is_origin_source
    assert docs["01-Perfil/perfil-mestre.md"].is_origin_source


def test_browsing_and_search_do_not_change_source_files(memory_root):
    before = {
        file.relative_to(memory_root): (file.read_bytes(), file.stat().st_mtime_ns)
        for file in memory_root.rglob("*.md")
    }
    service = MemoryService(memory_root)
    service.documents()
    service.read(ENTRY_FILE)
    service.search("referência")
    after = {
        file.relative_to(memory_root): (file.read_bytes(), file.stat().st_mtime_ns)
        for file in memory_root.rglob("*.md")
    }
    assert after == before


def test_paths_outside_memory_are_rejected(memory_root, tmp_path):
    outside = tmp_path / "outside.md"
    outside.write_text("fora", encoding="utf-8")
    with pytest.raises(ValueError):
        MemoryService(memory_root).read("../outside.md")
