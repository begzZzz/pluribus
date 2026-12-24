"""Per-user preferences, persisted locally as JSON.

Only preferences live here (memory folder, layout, visual options). Discovery
observations, window titles, conversation content and credentials are never
written to this file.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path

from pluribus.files import write_atomic

SCHEMA_VERSION = 1
MEMORY_LAYOUTS = ("auto", "cerebro", "generic")
AREA_LEVELS = ("free", "confirm", "local_only")
CLAUDE_DELIVERIES = ("assisted", "extension")  # 0.7: copy and paste, or the Claude Desktop extension (local MCP)
_KNOWN_KEYS = ("schema_version", "memory_path", "memory_layout", "reduce_motion", "area_levels", "ceo_platform",
               "claude_delivery", "assistant_ia", "voice", "voice_speed",
               "cloud_voice_id", "cloud_voice_name", "cloud_model", "brain_open", "assistant_name")
VOICES = ("windows", "dora", "alex", "santa", "faber", "cadu", "jeff",       # keys in desktop/neural_voice.py
          "elevenlabs")                                                      # the user's own, desktop/cloud_voice.py
CLOUD_MODELS = ("eleven_flash_v2_5", "eleven_v4")
VOICE_SPEEDS = (0.85, 1.0, 1.15, 1.3)
ASSISTANT_IAS = ("auto", "claude", "chatgpt", "gemini")


DEFAULT_NAME = "Pluribus"
_NAME = re.compile(r"[^\W\d_][\w\-]*(?: [\w\-]+){0,2}")
_IA_NAMES = ("claude", "chatgpt", "gpt", "codex", "gemini", "agy", "muse", "ceo", "time", "usuário", "usuario")


def valid_assistant_name(name) -> bool:
    """One to three words that the user can call aloud; an IA's name would hide who is answering."""
    return (type(name) is str and 2 <= len(name) <= 24 and _NAME.fullmatch(name) is not None
            and name.lower() not in _IA_NAMES)


def _normalize_area_levels(value) -> tuple[tuple[str, str], ...]:
    """Accept a mapping or pairs; return sorted (area, level) pairs. Raises on anything invalid."""
    if type(value) is dict:
        pairs = list(value.items())
    elif type(value) in (tuple, list):
        pairs = list(value)
    else:
        raise TypeError("area_levels must be a mapping of area to level")
    result: dict[str, str] = {}
    for pair in pairs:
        if type(pair) not in (tuple, list) or len(pair) != 2:
            raise TypeError("area_levels entries must be (area, level) pairs")
        area, level = pair
        if type(area) is not str or not area.strip() or "/" in area or "\\" in area:
            raise ValueError("area must be a top-level folder name")
        if level not in AREA_LEVELS:
            raise ValueError(f"level must be one of {AREA_LEVELS}")
        if area in result:
            raise ValueError("duplicate area in area_levels")
        result[area] = level
    return tuple(sorted(result.items(), key=lambda item: item[0].casefold()))


def default_settings_path() -> Path:
    """%APPDATA%\\Pluribus\\settings.json on Windows; ~/.pluribus elsewhere."""
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) / "Pluribus" if appdata else Path.home() / ".pluribus"
    return base / "settings.json"


@dataclass(frozen=True)
class UserSettings:
    memory_path: str | None = None
    memory_layout: str = "auto"
    reduce_motion: bool = False
    # Protection level per memory area; areas not listed are "local_only" (fail-closed).
    area_levels: tuple[tuple[str, str], ...] = ()
    # True: the IAs may read the whole memory without asking, whatever the levels. Writing always asks.
    brain_open: bool = False
    # The IA the user chose as CEO; None until the user chooses.
    ceo_platform: str | None = None
    # How requests reach Claude; the extension only when the user chooses it.
    claude_delivery: str = "assisted"
    # Who answers in the assistant; "auto" = the best one available for each question.
    assistant_ia: str = "auto"
    # What the assistant is called: how it introduces itself and what the user calls it.
    assistant_name: str = DEFAULT_NAME
    # Who reads aloud: "windows" or one of the neural voices, and how fast.
    voice: str = "windows"
    voice_speed: float = 1.0
    # The user's ElevenLabs voice. The key is never here: it stays in the Windows Credential Manager.
    cloud_voice_id: str = ""
    cloud_voice_name: str = ""
    cloud_model: str = "eleven_flash_v2_5"

    def __post_init__(self) -> None:
        object.__setattr__(self, "area_levels", _normalize_area_levels(self.area_levels))
        if self.ceo_platform is not None and (type(self.ceo_platform) is not str
                                              or not self.ceo_platform.strip()):
            raise ValueError("ceo_platform must be a non-empty string or None")
        if self.memory_path is not None and (type(self.memory_path) is not str or not self.memory_path.strip()):
            raise ValueError("memory_path must be a non-empty string or None")
        if self.memory_layout not in MEMORY_LAYOUTS:
            raise ValueError(f"memory_layout must be one of {MEMORY_LAYOUTS}")
        if type(self.reduce_motion) is not bool:
            raise TypeError("reduce_motion must be bool")
        if type(self.brain_open) is not bool:
            raise TypeError("brain_open must be bool")
        if self.claude_delivery not in CLAUDE_DELIVERIES:
            raise ValueError(f"claude_delivery must be one of {CLAUDE_DELIVERIES}")
        if self.assistant_ia not in ASSISTANT_IAS:
            raise ValueError(f"assistant_ia must be one of {ASSISTANT_IAS}")
        if not valid_assistant_name(self.assistant_name):
            raise ValueError("assistant_name must be a short name that is not an IA's")
        if self.voice not in VOICES:
            raise ValueError(f"voice must be one of {VOICES}")
        if self.voice_speed not in VOICE_SPEEDS:
            raise ValueError(f"voice_speed must be one of {VOICE_SPEEDS}")
        if type(self.cloud_voice_id) is not str or (self.cloud_voice_id and not self.cloud_voice_id.isalnum()):
            raise ValueError("cloud_voice_id must be letters and digits")
        if type(self.cloud_voice_name) is not str:
            raise TypeError("cloud_voice_name must be text")
        if self.cloud_model not in CLOUD_MODELS:
            raise ValueError(f"cloud_model must be one of {CLOUD_MODELS}")

    @property
    def memory_configured(self) -> bool:
        return self.memory_path is not None


@dataclass(frozen=True)
class SettingsLoad:
    settings: UserSettings
    problems: tuple[str, ...] = ()


class SettingsStore:
    """Load and atomically save UserSettings. A damaged file never crashes the app."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else default_settings_path()

    @property
    def _previous(self) -> Path:
        """The settings before the last change, in case the file gets damaged."""
        return self.path.with_name(self.path.name + ".anterior")

    def _read_raw(self, path: Path | None = None) -> tuple[dict | None, str | None]:
        try:
            text = (path or self.path).read_text(encoding="utf-8")
        except FileNotFoundError:
            return None, None
        except UnicodeDecodeError:
            return None, "invalid_json"
        except OSError:
            return None, "unreadable"
        try:
            raw = json.loads(text)
        except (ValueError, RecursionError):
            return None, "invalid_json"
        if type(raw) is not dict:
            return None, "invalid_json"
        return raw, None

    def load(self) -> SettingsLoad:
        raw, problem = self._read_raw()
        problems: list[str] = []
        if raw is None and problem is not None:
            raw, _ = self._read_raw(self._previous)
            problems.append("recovered")
        if raw is None:
            return SettingsLoad(UserSettings(), (problem,) if problem else ())
        version = raw.get("schema_version", SCHEMA_VERSION)
        if type(version) is not int or version > SCHEMA_VERSION:
            problems.append("unsupported_version")
        settings = UserSettings()
        for field, value in (("memory_path", raw.get("memory_path")),
                             ("memory_layout", raw.get("memory_layout", "auto")),
                             ("reduce_motion", raw.get("reduce_motion", False)),
                             ("area_levels", raw.get("area_levels", {})),
                             # Only the user's own "yes" opens the memory: a file without the answer is closed.
                             ("brain_open", raw.get("brain_open", False)),
                             ("ceo_platform", raw.get("ceo_platform")),
                             ("claude_delivery", raw.get("claude_delivery", "assisted")),
                             ("assistant_ia", raw.get("assistant_ia", "auto")),
                             ("assistant_name", raw.get("assistant_name", DEFAULT_NAME)),
                             ("voice", raw.get("voice", "windows")),
                             ("voice_speed", raw.get("voice_speed", 1.0)),
                             ("cloud_voice_id", raw.get("cloud_voice_id", "")),
                             ("cloud_voice_name", raw.get("cloud_voice_name", "")),
                             ("cloud_model", raw.get("cloud_model", "eleven_flash_v2_5"))):
            try:
                settings = replace(settings, **{field: value})
            except (TypeError, ValueError):
                problems.append(f"invalid_{field}")
        return SettingsLoad(settings, tuple(problems))

    def save(self, settings: UserSettings) -> None:
        if type(settings) is not UserSettings:
            raise TypeError("settings must be UserSettings")
        raw, problem = self._read_raw()
        if problem == "invalid_json":
            # Keep the damaged file for inspection instead of silently discarding it.
            os.replace(self.path, self.path.with_name(self.path.name + ".invalid"))
        # Unknown keys written by a newer version are preserved.
        data = {key: value for key, value in (raw or {}).items() if key not in _KNOWN_KEYS}
        data.update(schema_version=SCHEMA_VERSION, memory_path=settings.memory_path,
                    memory_layout=settings.memory_layout, reduce_motion=settings.reduce_motion,
                    area_levels=dict(settings.area_levels), ceo_platform=settings.ceo_platform,
                    claude_delivery=settings.claude_delivery, assistant_ia=settings.assistant_ia,
                    voice=settings.voice, voice_speed=settings.voice_speed,
                    cloud_voice_id=settings.cloud_voice_id, cloud_voice_name=settings.cloud_voice_name,
                    cloud_model=settings.cloud_model, brain_open=settings.brain_open,
                    assistant_name=settings.assistant_name)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if raw is not None:
            write_atomic(self._previous, json.dumps(raw, ensure_ascii=False, indent=2).encode("utf-8"), ".settings-")
        write_atomic(self.path, json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"), ".settings-")


class InMemorySettingsStore:
    """Non-persistent store, used when no file should be touched (tests, previews)."""

    def __init__(self, settings: UserSettings | None = None) -> None:
        self._settings = settings or UserSettings()

    def load(self) -> SettingsLoad:
        return SettingsLoad(self._settings)

    def save(self, settings: UserSettings) -> None:
        if type(settings) is not UserSettings:
            raise TypeError("settings must be UserSettings")
        self._settings = settings
