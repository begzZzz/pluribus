"""The user's own ElevenLabs voice (1.0), used only after the user connects an account.

What leaves the PC is the text of each sentence said aloud, to api.elevenlabs.io and nowhere else. Two kinds
never go: what came straight from the brain on this PC (local searches, the Inbox) and a sentence that looks
like it has sensitive data. Those, and any failure of the service, use a voice of this PC.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

from PySide6.QtCore import QObject, Signal

from pluribus.desktop.neural_voice import (
    VOICES, NeuralMouth, NeuralVoice, Speaker, engine_installed, load_voice, readable, to_pcm, voice_ready,
)
from pluribus.orchestration.sensitive import find_sensitive

log = logging.getLogger(__name__)
API = "https://api.elevenlabs.io"
KEYS_PAGE = "https://elevenlabs.io/app/settings/api-keys"
SECRET = "elevenlabs"
CLOUD_KEY = "elevenlabs"            # in the list of voices of the settings
RATE = 22_050
MODELS = (("eleven_flash_v2_5", "Mais rápida, gasta menos"), ("eleven_v4", "Mais expressiva, gasta o dobro"))
_WITH_SPEED = ("eleven_flash_v2_5",)
_KEY = re.compile(r"^[A-Za-z0-9_-]{16,200}$")
_VOICE_ID = re.compile(r"^[A-Za-z0-9]{8,64}$")
RETRY_S = 60


class CloudError(Exception):
    """`lasting`: trying again now would give the same result."""

    def __init__(self, reason: str, lasting: bool = False) -> None:
        super().__init__(reason)
        self.lasting = lasting


@dataclass(frozen=True)
class CloudVoice:
    voice_id: str
    label: str
    model: str = MODELS[0][0]
    key: str = CLOUD_KEY


_REASONS = {
    "invalid_api_key": "a chave não é válida", "missing_api_key": "a chave não é válida",
    "insufficient_credits": "os créditos acabaram", "quota_exceeded": "os créditos acabaram",
    "insufficient_permissions": "a chave não tem permissão para isto", "missing_permissions": "a chave não tem permissão para isto",
    "subscription_required": "esta voz pede um plano pago", "paid_plan_required": "esta voz pede um plano pago",
    "voice_not_found": "a voz não existe mais na conta",
    "detected_unusual_activity": "a conta foi bloqueada por atividade incomum; veja no site",
}


def _problem(status: int, body: bytes) -> CloudError:
    try:
        detail = json.loads(body.decode("utf-8", "replace")).get("detail")
    except (ValueError, AttributeError):
        detail = None
    codes = [str(detail.get(name, "")) for name in ("code", "status")] if type(detail) is dict else []
    known = next((_REASONS[code] for code in codes if code in _REASONS), "")
    log.warning("ElevenLabs respondeu %d (%s)", status, re.sub(r"[^a-z_]", "", codes[0])[:60] if codes else "")
    if known:
        return CloudError(known, True)
    if status in (401, 402, 403, 404):
        return CloudError({401: "a chave não é válida", 402: "os créditos acabaram", 404: "a voz não existe mais na conta"}.get(
            status, "a chave não tem permissão para isto"), True)
    if status == 429:
        return CloudError("muitos pedidos ao mesmo tempo")
    return CloudError("o serviço falhou" if status >= 500 else "o pedido foi recusado", 400 <= status < 500)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_more):
        return None                          # the key never follows a redirect to another address


class ElevenLabs:
    """The few calls Pluribus makes. Blocking: always in another thread."""

    def __init__(self, key: str, base: str = API) -> None:
        self._key, self._base = key, base
        self._open = urllib.request.build_opener(_NoRedirect).open

    def _ask(self, path: str, body: dict | None = None, timeout: float = 15):
        if not valid_key(self._key):
            raise CloudError("a chave não é válida", True)
        request = urllib.request.Request(self._base + path, headers={"xi-api-key": self._key, "Content-Type": "application/json"},
                                         data=None if body is None else json.dumps(body).encode("utf-8"))
        try:
            return self._open(request, timeout=timeout)
        except urllib.error.HTTPError as error:
            with error:
                raise _problem(error.code, error.read(20_000)) from None
        except (OSError, ValueError):
            raise CloudError("sem resposta da internet") from None

    def _json(self, path: str) -> dict:
        try:
            with self._ask(path) as answer:
                data = json.loads(answer.read(8_000_000).decode("utf-8"))
        except (OSError, ValueError):
            raise CloudError("a resposta não foi entendida") from None
        return data if type(data) is dict else {}

    def voices(self) -> list[tuple[str, str, bool]]:
        """(id, name, made by the user), the user's own first."""
        found = []
        for item in self._json("/v2/voices?page_size=100").get("voices") or ():
            if type(item) is dict and _VOICE_ID.match(str(item.get("voice_id", ""))):
                own = item.get("category") in ("generated", "cloned") or item.get("is_owner") is True
                found.append((item["voice_id"], str(item.get("name") or "Sem nome")[:80], own))
        return sorted(found, key=lambda voice: (not voice[2], voice[1].casefold()))

    def credits(self) -> tuple[int, int] | None:
        """(used, limit) of the month; None when the key may not see it."""
        try:
            data = self._json("/v1/user/subscription")
        except CloudError:
            return None
        used, limit = data.get("character_count"), data.get("character_limit")
        return (used, limit) if type(used) is int and type(limit) is int else None

    def settings(self, voice_id: str) -> dict:
        """How the user tuned this voice on the site: kept when only the speed changes."""
        data = self._json(f"/v1/voices/{voice_id}/settings")
        return {name: data[name] for name in ("stability", "similarity_boost", "style", "use_speaker_boost", "speed")
                if type(data.get(name)) in (int, float, bool)}

    def speak(self, voice: CloudVoice, text: str, tuning: dict | None = None) -> Iterator[bytes]:
        """16-bit mono pieces, as they are made."""
        body = {"text": text, "model_id": voice.model, "language_code": "pt"}
        if tuning:
            body["voice_settings"] = tuning
        with self._ask(f"/v1/text-to-speech/{voice.voice_id}/stream?output_format=pcm_{RATE}", body, timeout=20) as answer:
            rest = b""
            while True:
                try:
                    piece = answer.read1(16_384)
                except OSError:
                    raise CloudError("a fala parou no meio") from None
                if not piece:
                    return
                piece = rest + piece
                even = len(piece) // 2 * 2       # never half a sample
                rest = piece[even:]
                if even:
                    yield piece[:even]


def valid_key(key: str) -> bool:
    return bool(_KEY.match(key))


def _resampled(pcm: bytes, rate: int) -> bytes:
    if rate == RATE:
        return pcm
    import numpy as np
    samples = np.frombuffer(pcm, dtype=np.int16)
    places = np.arange(0, len(samples), rate / RATE)
    return np.interp(places, np.arange(len(samples)), samples).astype(np.int16).tobytes()


class CloudMouth(NeuralMouth):
    """Same way of speaking as the neural voices, with the sound made by ElevenLabs."""
    leaves_pc = True

    def __init__(self, voice: CloudVoice, speed: float, key: Callable[[], str], folder: Callable[[], Path],
                 speaker: Speaker | None = None, service=ElevenLabs, loader=load_voice, parent=None) -> None:
        super().__init__(voice, speed, folder, speaker, loader, parent)
        self._key, self._service = key, service
        self._tuning: dict | None = None
        self._down_until = 0.0
        self._told = self._note = ""
        self._here = False

    # ----- ready -----
    def set_speed(self, speed: float) -> None:
        if speed != self.speed:
            self.speed, self._tuning = speed, None

    @property
    def ready(self) -> bool:
        return bool(self._key())

    def _tune(self, client) -> None:
        if self.voice.model in _WITH_SPEED and self._tuning is None:
            tuning = client.settings(self.voice.voice_id)
            if self.speed != 1.0:
                tuning["speed"] = max(0.7, min(1.2, self.speed))       # the limits of the service
            self._tuning = tuning

    def prepare(self) -> None:
        def work() -> None:
            try:
                self._tune(self._service(self._key()))
            except CloudError as error:
                if error.lasting:
                    self.prepared.emit(f"ElevenLabs: {error}.")
                    return                       # without internet now it may still work later
            self.prepared.emit("")
        threading.Thread(target=work, name="pluribus-voz-nuvem", daemon=True).start()

    def try_again(self) -> None:
        """The user clicked Ouvir: maybe the credits or the key were put right."""
        self._down_until, self._told = 0.0, ""

    # ----- the voice of this PC, for when the other cannot or may not -----
    def _local(self) -> NeuralVoice | None:
        if not engine_installed():
            return None
        ready = [voice for voice in VOICES if voice_ready(voice, self._folder())]
        return next((voice for voice in ready if voice.family == "piper"), ready[0] if ready else None)

    @property
    def has_local(self) -> bool:
        return self._local() is not None

    def _local_sound(self, text: str) -> bytes:
        with self._lock:
            if self._engine is None:
                self._engine = self._loader(self._local(), self._folder())
            engine = self._engine
        return _resampled(to_pcm(engine.create(readable(text), min(self.speed, 1.3)), engine.rate), engine.rate)

    # ----- one speech -----
    def begin(self) -> bool:
        self.problem = self._note = ""
        return super().begin()

    def add(self, text: str) -> None:
        self._put((text, False))

    def say(self, text: str, here: bool = False) -> bool:
        """`here`: this text must not leave the PC."""
        self._here = here
        return super().say(text)

    def _put(self, item) -> None:
        if type(item) is tuple and self._here:
            item = (item[0], True)
        if item is None:
            self._here = False
        super()._put(item)

    def _sound(self, ticket: int, item) -> None:
        text, here = item
        here = here or bool(find_sensitive(text))
        made, gap = False, b"\0" * (RATE // 8 * 2)
        if not here and time.monotonic() >= self._down_until:
            try:
                client = self._service(self._key())
                self._tune(client)
                for piece in client.speak(self.voice, readable(text), self._tuning):
                    if ticket != self._ticket:
                        return                   # stopped: the rest is not even downloaded
                    made = True
                    self._made.emit(ticket, piece, RATE)
                if made:
                    self._made.emit(ticket, gap, RATE)
                    return
                raise CloudError("o serviço não devolveu som")
            except CloudError as error:
                self._fail(error)
                if made:
                    return                       # part of the sentence was heard: do not say it twice
        if self.has_local:
            self._made.emit(ticket, self._local_sound(text) + gap, RATE)
        elif here:
            self._note = "Um trecho com dados sensíveis não foi lido em voz alta: ele está na tela."

    def _fail(self, error: CloudError) -> None:
        self._down_until = float("inf") if error.lasting else time.monotonic() + RETRY_S
        reason = f"ElevenLabs: {error}."
        if self.has_local:
            if self._told != reason:             # once for each reason, not at every sentence
                self._told = self._note = reason
                self._note += " Usei a voz deste PC."
        else:
            self._note = f"{reason} Por enquanto, uso a voz do Windows."
            self.prepared.emit(reason)           # from the next answer on, the voice of Windows

    def _ended(self) -> None:
        self.problem, self._note = self._note, ""
        super()._ended()


class CloudAccount(QObject):
    """Connecting the account, for the settings. The work is done in the background."""
    listed = Signal(object, object, str)       # voices, credits, problem

    def __init__(self, secrets, service=ElevenLabs, parent=None) -> None:
        super().__init__(parent)
        self._secrets, self._service, self._turn = secrets, service, 0

    @property
    def secrets(self):
        return self._secrets

    @property
    def key(self) -> str:
        return self._secrets.get(SECRET)

    def client(self):
        return self._service(self.key)

    def connect_with(self, key: str) -> None:
        """Keep the key only after the service accepted it."""
        key = key.strip()
        if not valid_key(key):
            self.listed.emit((), None, "Isto não parece uma chave do ElevenLabs. Copie a chave inteira, sem espaços.")
            return
        self._look(key, True)

    def refresh(self) -> None:
        if self.key:
            self._look(self.key, False)

    def forget(self) -> bool:
        self._turn += 1
        return self._secrets.forget(SECRET)

    def _look(self, key: str, keep: bool) -> None:
        self._turn += 1
        turn = self._turn

        def work() -> None:
            try:
                client = self._service(key)
                voices, credits = client.voices(), client.credits()
            except CloudError as error:
                if turn == self._turn:
                    self.listed.emit((), None, f"Não deu certo: {error}.")
                return
            if turn != self._turn:
                return
            if keep and not self._secrets.set(SECRET, key):
                self.listed.emit((), None, "O Windows não deixou guardar a chave no cofre dele.")
                return
            self.listed.emit(voices, credits, "" if voices else "A conta respondeu, mas não tem nenhuma voz.")
        threading.Thread(target=work, name="pluribus-elevenlabs", daemon=True).start()
