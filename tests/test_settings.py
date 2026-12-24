import json
from pathlib import Path

import pytest

from pluribus.settings import (
    SCHEMA_VERSION, InMemorySettingsStore, SettingsStore, UserSettings, default_settings_path,
)


def test_missing_file_gives_defaults_without_problems(tmp_path: Path):
    loaded = SettingsStore(tmp_path / "settings.json").load()
    assert loaded.settings == UserSettings()
    assert loaded.problems == ()
    assert not loaded.settings.memory_configured


def test_save_and_load_round_trip(tmp_path: Path):
    store = SettingsStore(tmp_path / "sub" / "settings.json")
    settings = UserSettings(memory_path=r"C:\Memória", memory_layout="generic", reduce_motion=True)
    store.save(settings)
    assert store.load().settings == settings
    data = json.loads(store.path.read_text(encoding="utf-8"))
    assert data["schema_version"] == SCHEMA_VERSION
    assert set(data) == {"schema_version", "memory_path", "memory_layout", "reduce_motion", "area_levels", "ceo_platform",
                         "claude_delivery", "assistant_ia", "voice", "voice_speed", "cloud_voice_id", "cloud_voice_name", "cloud_model", "brain_open", "assistant_name"}
    assert [p.name for p in store.path.parent.iterdir()] == ["settings.json"]  # no temp files left


def test_damaged_file_does_not_crash_and_is_kept_on_save(tmp_path: Path):
    path = tmp_path / "settings.json"
    path.write_text("{ isto não é json", encoding="utf-8")
    store = SettingsStore(path)
    loaded = store.load()
    assert loaded.settings == UserSettings() and loaded.problems == ("invalid_json",)
    store.save(UserSettings(reduce_motion=True))
    assert (tmp_path / "settings.json.invalid").read_text(encoding="utf-8") == "{ isto não é json"
    assert store.load().settings.reduce_motion is True


def test_invalid_fields_fall_back_individually(tmp_path: Path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"memory_path": 42, "memory_layout": "estranho", "reduce_motion": True}),
                    encoding="utf-8")
    loaded = SettingsStore(path).load()
    assert loaded.settings == UserSettings(reduce_motion=True)
    assert set(loaded.problems) == {"invalid_memory_path", "invalid_memory_layout"}


def test_newer_schema_is_flagged_and_unknown_keys_preserved(tmp_path: Path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"schema_version": SCHEMA_VERSION + 1, "futuro": [1, 2]}), encoding="utf-8")
    store = SettingsStore(path)
    assert "unsupported_version" in store.load().problems
    store.save(UserSettings())
    assert json.loads(path.read_text(encoding="utf-8"))["futuro"] == [1, 2]


@pytest.mark.parametrize("kwargs", [
    dict(memory_path=""), dict(memory_path="   "), dict(memory_layout="x"), dict(reduce_motion="sim"),
])
def test_invalid_settings_are_rejected(kwargs):
    with pytest.raises((TypeError, ValueError)):
        UserSettings(**kwargs)


def test_default_path_uses_appdata(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert default_settings_path() == tmp_path / "Pluribus" / "settings.json"
    monkeypatch.delenv("APPDATA")
    assert default_settings_path().parent.name == ".pluribus"


def test_settings_never_hold_discovery_or_content_fields():
    assert set(UserSettings.__dataclass_fields__) == {"memory_path", "memory_layout", "reduce_motion",
                                                      "area_levels", "ceo_platform", "claude_delivery", "assistant_ia", "voice", "voice_speed", "cloud_voice_id", "cloud_voice_name", "cloud_model", "brain_open", "assistant_name"}


def test_in_memory_store_round_trip():
    store = InMemorySettingsStore()
    store.save(UserSettings(reduce_motion=True))
    assert store.load().settings.reduce_motion
    with pytest.raises(TypeError):
        store.save({"reduce_motion": True})
