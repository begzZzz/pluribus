from dataclasses import fields, is_dataclass
from pathlib import Path

import pytest

from pluribus.desktop.viewmodels import Tone, build_home_view_model
from pluribus.intelligences.contracts import DesktopDiscoveryScan
from pluribus.intelligences.models import DiscoveryState as D
from pluribus.intelligences.service import IntelligenceCatalogService
from pluribus.memory import MemoryService

# Stems, so feminine/plural forms ("Conectada", "logadas") are caught too.
FORBIDDEN_CLAIMS = ("conectad", "logad", "online", "sincroniz", "atualizad", "autenticad")


class TableProvider:
    def __init__(self, table):
        self.table = table

    def discover(self, config):
        return self.table.get(config.platform_id, DesktopDiscoveryScan(D.NOT_FOUND, D.NOT_FOUND))


def _records(table=None, refresh=True):
    service = IntelligenceCatalogService(desktop_discovery_provider=TableProvider(table or {}))
    if refresh:
        service.refresh()
    return service.catalog.all()


def _texts(value):
    """Every string reachable in a (nested) ViewModel."""
    if isinstance(value, str):
        yield value
    elif is_dataclass(value):
        for item in fields(value):
            yield from _texts(getattr(value, item.name))
    elif isinstance(value, tuple):
        for item in value:
            yield from _texts(item)


def _memory(root: Path) -> MemoryService:
    for folder in ("Trabalho", "Finanças", "Cardápio Novo", "Projetos", "Pessoal", "Estratégia", "Saúde", "Inbox"):
        (root / folder).mkdir()
    (root / "Trabalho" / "a.md").write_text("x", encoding="utf-8")
    for name in ("revisar parecer", "ideia", "c", "d", "e", "f"):
        (root / "Inbox" / f"{name}.md").write_text("x", encoding="utf-8")
    return MemoryService(root)


def test_platform_cards_show_real_discovery_states(tmp_path):
    records = _records({
        "chatgpt": DesktopDiscoveryScan(D.FOUND, D.FOUND, True, executable_name="ChatGPT.exe"),
        "gemini": DesktopDiscoveryScan(D.INDETERMINATE, D.NOT_FOUND),
        "claude": DesktopDiscoveryScan(D.FOUND, D.ERROR, error="OSError"),
    })
    cards = {card.platform_id: card for card in build_home_view_model(records, _memory(tmp_path)).platforms}
    assert (cards["chatgpt"].state_label, cards["chatgpt"].tone) == ("Aberto", Tone.OK)
    assert "login não verificado" in cards["chatgpt"].detail
    assert (cards["gemini"].state_label, cards["gemini"].tone) == ("Inconclusivo", Tone.WARNING)
    assert (cards["claude"].state_label, cards["claude"].tone) == ("Erro na verificação", Tone.ERROR)
    assert (cards["muse"].state_label, cards["muse"].tone) == ("Não está aberto", Tone.NEUTRAL)


def test_unchecked_platforms_are_not_checked_not_absent(tmp_path):
    view = build_home_view_model(_records(refresh=False), _memory(tmp_path))
    assert {card.state_label for card in view.platforms} == {"Não verificado"}


def test_no_text_claims_unverified_states(tmp_path):
    records = _records({"chatgpt": DesktopDiscoveryScan(D.FOUND, D.FOUND, True, executable_name="ChatGPT.exe")})
    for view in (build_home_view_model(records, _memory(tmp_path)),
                 build_home_view_model(records, MemoryService(None))):
        for text in _texts(view):
            assert not any(claim in text.casefold() for claim in FORBIDDEN_CLAIMS), text


def test_areas_come_from_the_users_memory_with_overflow(tmp_path):
    view = build_home_view_model(_records(), _memory(tmp_path))
    assert view.areas == ("Cardápio Novo", "Estratégia", "Finanças", "Pessoal", "Projetos", "Saúde")
    assert view.areas_overflow == 1
    assert "Inbox" not in view.areas


def test_inbox_lists_names_read_only_and_limited(tmp_path):
    inbox = build_home_view_model(_records(), _memory(tmp_path)).inbox
    assert inbox.available and inbox.total == 6
    assert len(inbox.items) == 5
    assert inbox.items == ("c", "d", "e", "f", "ideia")  # alphabetical, file names without .md


def test_first_run_without_memory(monkeypatch):
    monkeypatch.delenv("PLURIBUS_MEMORY_PATH", raising=False)
    view = build_home_view_model(_records(), MemoryService())
    assert view.first_run
    assert not view.memory.configured and view.memory.tone == Tone.WARNING
    assert view.areas == () and not view.inbox.available


def test_missing_memory_folder_is_an_error_not_first_run(tmp_path):
    view = build_home_view_model(_records(), MemoryService(tmp_path / "sumiu"))
    assert not view.first_run
    assert view.memory.status_label == "Pasta não encontrada" and view.memory.tone == Tone.ERROR


def test_the_menu_has_only_what_works(tmp_path):
    view = build_home_view_model(_records(), _memory(tmp_path))
    assert [item.key for item in view.nav] == ["home", "flow", "integrate", "intelligences", "memory",
                                               "settings"]
    assert all(item.enabled and not item.hint for item in view.nav)      # 1.0: nothing "Em breve"


def test_cards_offer_only_core_paths_never_api(tmp_path):
    cards = {card.platform_id: card for card in build_home_view_model(_records(), _memory(tmp_path)).platforms}
    for card in cards.values():
        assert card.paths and all("API" not in path for path in card.paths)
    assert "Extensão do Claude Desktop" in cards["claude"].paths
    assert not any("Extensão" in path for path in cards["chatgpt"].paths)
    assert all("Modo assistido" in card.paths for card in cards.values())  # works since 0.6


@pytest.mark.parametrize("platform_id", ["chatgpt", "gemini", "claude", "muse"])
def test_view_never_exposes_paths_or_window_identifiers(tmp_path, platform_id):
    records = _records({platform_id: DesktopDiscoveryScan(D.FOUND, D.FOUND, True,
                                                          executable_name={"chatgpt": "ChatGPT.exe",
                                                                           "gemini": "Gemini.exe",
                                                                           "claude": "Claude.exe",
                                                                           "muse": "Muse.Root.exe"}[platform_id],
                                                          window_class="Chrome_WidgetWin_1")})
    memory = _memory(tmp_path)
    texts = " ".join(_texts(build_home_view_model(records, memory)))
    assert str(tmp_path) not in texts  # only the folder name is shown, not the full path
    assert ".exe" not in texts and "Chrome_WidgetWin_1" not in texts
