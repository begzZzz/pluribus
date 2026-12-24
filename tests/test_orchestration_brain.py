from pathlib import Path

import pytest

from pluribus.memory import MemoryService
from pluribus.orchestration import AreaLevel, build_brain_index, find_sensitive, SensitiveKind
from pluribus.settings import SettingsStore, UserSettings


def _memory(tmp_path: Path) -> MemoryService:
    (tmp_path / "Projetos").mkdir()
    (tmp_path / "Trabalho").mkdir()
    (tmp_path / "Estilo").mkdir()
    (tmp_path / "Projetos" / "site.md").write_text("intro\n# Site novo\ncorpo secreto", encoding="utf-8")
    (tmp_path / "Trabalho" / "parecer-cliente.md").write_text("# Parecer do cliente X\n", encoding="utf-8")
    (tmp_path / "Estilo" / "guia.md").write_text("sem título", encoding="utf-8")
    (tmp_path / "leia.md").write_text("# Início\n", encoding="utf-8")
    return MemoryService(tmp_path, layout="generic")


def test_unclassified_areas_never_leave_and_are_not_read(tmp_path: Path):
    memory = _memory(tmp_path)
    reads = []
    original = memory.read
    memory.read = lambda path: reads.append(path) or original(path)
    index = build_brain_index(memory, {})
    assert all(entry.level is AreaLevel.LOCAL_ONLY for entry in index.entries)
    assert index.shareable() == ()
    assert reads == []
    assert "parecer" not in index.to_prompt_text()


def test_index_lists_names_and_titles_but_never_content(tmp_path: Path):
    index = build_brain_index(_memory(tmp_path), {
        "Projetos": AreaLevel.FREE, "Estilo": AreaLevel.CONFIRM, "Trabalho": AreaLevel.LOCAL_ONLY,
    })
    text = index.to_prompt_text()
    assert "Projetos/site.md — Site novo" in text
    assert "Estilo/guia.md — guia" in text
    assert "corpo secreto" not in text
    assert "Trabalho" not in text and "cliente" not in text
    assert "leia.md" not in text  # root area not classified -> local only


def test_unreadable_file_is_kept_out_with_a_problem(tmp_path: Path):
    memory = _memory(tmp_path)
    (tmp_path / "Projetos" / "ruim.md").write_bytes(b"\xff\xfe\x00bad")
    index = build_brain_index(memory, {"Projetos": AreaLevel.FREE})
    assert index.get("Projetos/ruim.md") is None
    assert any("ruim.md" in problem for problem in index.problems)


def test_title_is_cleaned_and_limited(tmp_path: Path):
    (tmp_path / "A").mkdir()
    (tmp_path / "A" / "x.md").write_text("# " + "t" * 300 + "\x07", encoding="utf-8")
    index = build_brain_index(MemoryService(tmp_path, layout="generic"), {"A": AreaLevel.FREE})
    title = index.get("A/x.md").title
    assert len(title) == 120 and title.endswith("…") and "\x07" not in title


def test_area_levels_round_trip_in_settings(tmp_path: Path):
    store = SettingsStore(tmp_path / "settings.json")
    settings = UserSettings(area_levels={"Trabalho": "local_only", "Projetos": "free"})
    assert settings.area_levels == (("Projetos", "free"), ("Trabalho", "local_only"))
    store.save(settings)
    assert store.load().settings == settings


@pytest.mark.parametrize("bad", [{"A/B": "free"}, {"A": "public"}, {"": "free"}, "free", [("A",)]])
def test_invalid_area_levels_are_rejected(bad):
    with pytest.raises((TypeError, ValueError)):
        UserSettings(area_levels=bad)


def test_invalid_area_levels_in_file_fall_back(tmp_path: Path):
    path = tmp_path / "settings.json"
    path.write_text('{"area_levels": {"A": "todo mundo"}, "reduce_motion": true}', encoding="utf-8")
    loaded = SettingsStore(path).load()
    assert loaded.settings.area_levels == () and loaded.settings.reduce_motion is True
    assert loaded.problems == ("invalid_area_levels",)


def test_sensitive_detector_finds_brazilian_identifiers():
    text = ("CPF 529.982.247-25\ncnpj 11222333000181\nmail fulano@exemplo.com.br\n"
            "tel (11) 98765-4321\nvalor R$ 1.234,56\nnúmero qualquer 12345678901")
    kinds = [finding.kind for finding in find_sensitive(text)]
    assert kinds == [SensitiveKind.CPF, SensitiveKind.CNPJ, SensitiveKind.EMAIL, SensitiveKind.PHONE,
                     SensitiveKind.MONEY]
    assert [finding.line for finding in find_sensitive(text)] == [1, 2, 3, 4, 5]
    assert all("529.982" not in finding.masked for finding in find_sensitive(text))


def test_sensitive_detector_is_quiet_on_plain_text():
    assert find_sensitive("Um post sobre organização pessoal com 3 ideias e 2024 como ano.") == ()
