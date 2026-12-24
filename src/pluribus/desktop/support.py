""""Está gostando do app? Me mande um cafezinho!" (1.0): how who likes Pluribus can thank its author.

One small window, after hours of real use: twice in a lifetime at most, and never again after a yes. Pluribus moves no
money and asks nothing about who gives: it copies the Pix key or opens the PayPal page. While both are empty, nothing
about this appears.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from pluribus.files import write_atomic

PIX_KEY = "fa21d22f-f7d6-400e-9871-c1b0a5688aa3"        # public on purpose: the random key (chave aleatória): 8-4-4-4-12 letters and numbers. Never a CPF, phone or e-mail
PAYPAL = ""         # https://www.paypal.com/... or https://paypal.me/...

TITLE = "Está gostando do app?"
TEXT = "Me mande um cafezinho! O Pluribus é gratuito e continua gratuito: isto é só um agradecimento, do valor que você quiser."
_PIX = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
_PAYPAL = re.compile(r"^https://(?:www\.)?(?:paypal\.com|paypal\.me)/[\w./?=&%-]+$")


def pix_key() -> str:
    return PIX_KEY if _PIX.match(PIX_KEY) else ""


def paypal() -> str:
    return PAYPAL if _PAYPAL.match(PAYPAL) else ""


def available() -> bool:
    return bool(pix_key() or paypal())


FIRST, AGAIN = 8 * 60, 40 * 60      # minutes of use: the first time, and the last one


class Usage:
    """Minutes with Pluribus in front of the user. It stays on this PC and serves only for this."""

    def __init__(self, file: Path | None = None) -> None:
        self._file, self._state = file, {"minutes": 0, "asked": 0, "thanked": False}
        try:
            raw = json.loads(file.read_text(encoding="utf-8")) if file is not None else {}
            self._state.update({key: raw[key] for key in self._state if type(raw.get(key)) is type(self._state[key])})
        except (OSError, ValueError, AttributeError):
            pass

    @property
    def settled(self) -> bool:
        return self._state["thanked"] or self._state["asked"] >= 2

    def due(self) -> bool:
        return not self.settled and self._state["minutes"] >= (AGAIN if self._state["asked"] else FIRST)

    def add_minute(self) -> None:
        self._keep(minutes=self._state["minutes"] + 1)

    def asked(self) -> None:
        self._keep(asked=self._state["asked"] + 1)

    def thank(self) -> None:
        self._keep(thanked=True)

    def _keep(self, **changes) -> None:
        self._state.update(changes)
        if self._file is not None:
            try:
                write_atomic(self._file, json.dumps(self._state).encode("utf-8"), ".uso-")
            except OSError:
                pass        # it only counts again
