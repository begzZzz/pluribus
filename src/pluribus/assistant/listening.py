"""When speech starts and ends (1.0), from the loudness of the microphone.

Adapted from the "ears" of Open Ultron (Copyright 2026 Nitish, Apache-2.0,
https://github.com/codeWithNitish01/OpenUltron): the threshold follows the room's noise and
the moment before the first loud chunk is kept, because words start softly. Changes: no
wake word, no sound library, and the rules live apart from the microphone, so they can be tested.
"""

from __future__ import annotations

import math
from array import array
from collections import deque
from enum import Enum

SAMPLE_RATE = 16_000
CHUNK_MS = 80
CHUNK_BYTES = SAMPLE_RATE * CHUNK_MS // 1000 * 2       # 16-bit mono
PAUSE_MS = 700                # silence that ends a phrase
MAX_PHRASE_MS = 30_000
GIVE_UP_MS = 9_000            # nobody spoke: stop listening
MIN_VOICE_MS = 240            # shorter than this is a click or a cough


class Heard(str, Enum):
    WAITING = "esperando"
    SPEAKING = "falando"
    PHRASE = "frase"
    NOTHING = "nada"


def loudness(chunk: bytes) -> float:
    samples = array("h", chunk[: len(chunk) // 2 * 2])
    return math.sqrt(sum(value * value for value in samples) / len(samples)) if samples else 0.0


class SpeechDetector:
    def __init__(self) -> None:
        self.noise = 300.0
        self.reset()

    def reset(self) -> None:
        """Ready for a new phrase; what was learned about the room's noise stays."""
        self._before: deque[bytes] = deque(maxlen=5)
        self._frames: list[bytes] = []
        self._rest = b""
        self._elapsed = self._quiet = self._voiced = 0
        self.level = 0.0

    @property
    def audio(self) -> bytes:
        return b"".join(self._frames)

    def feed(self, data: bytes) -> Heard:
        self._rest += data
        state = Heard.SPEAKING if self._frames else Heard.WAITING
        while len(self._rest) >= CHUNK_BYTES:
            chunk, self._rest = self._rest[:CHUNK_BYTES], self._rest[CHUNK_BYTES:]
            state = self._chunk(chunk)
            if state in (Heard.PHRASE, Heard.NOTHING):
                break
        return state

    def _chunk(self, chunk: bytes) -> Heard:
        level = loudness(chunk)
        self.level = min(1.0, level / 6000)
        self._elapsed += CHUNK_MS
        if not self._frames:
            if level > max(self.noise * 3, 500):
                self._frames = [*self._before, chunk]
                self._voiced, self._quiet, self._elapsed = CHUNK_MS, 0, 0
                return Heard.SPEAKING
            self.noise = self.noise * 0.95 + level * 0.05
            self._before.append(chunk)
            return Heard.NOTHING if self._elapsed >= GIVE_UP_MS else Heard.WAITING
        self._frames.append(chunk)
        # Staying in needs less than getting in: a quiet microphone dips in the middle of words.
        if level > max(self.noise * 2, 350):
            self._voiced += CHUNK_MS
            self._quiet = 0
        else:
            self._quiet += CHUNK_MS
        if self._quiet >= PAUSE_MS or self._elapsed >= MAX_PHRASE_MS:
            if self._voiced < MIN_VOICE_MS:
                self._frames, self._elapsed = [], 0
                return Heard.WAITING
            return Heard.PHRASE
        return Heard.SPEAKING
