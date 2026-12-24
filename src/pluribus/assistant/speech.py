"""Speaking while the answer is still being written (1.0): whole sentences, as soon as they are ready."""

from __future__ import annotations

import re

from pluribus.assistant.chat import for_speech

LIMIT_CHARS = 900                 # longer answers are read on the screen
_END = re.compile(r"[.!?…]+[\"'”’)\]]*\s+|\n+")
_STOP = re.compile(r"```|\{\s*\"pluribus")       # code or a proposal: not for reading aloud
_ABBREVIATION = re.compile(r"(?:\b(?:sr|sra|dr|dra|prof|ex|art|n|av|etc|p|vs|aprox|núm)|\b[A-Z]|^\s*\d+)\.\s*$", re.I)
MORE = "O resto está na tela."


class SentenceFeed:
    """`feed` gets the text in pieces and returns sentences to say; `finish` returns what is left."""

    def __init__(self) -> None:
        self._text, self._used, self._said, self.closed = "", 0, 0, False

    def _clean(self, raw: str) -> str:
        text = for_speech(raw)
        return text if re.search(r"\w", text) else ""

    def _take(self, end: int) -> list[str]:
        """Sentences between what was used and `end`; short ones wait for company ("Oi. ")."""
        said, start, position = [], self._used, self._used
        while not self.closed:
            match = _END.search(self._text, position, end)
            if match is None:
                break
            position = match.end()
            piece = self._text[start:position]
            if len(piece.strip()) < 12 or _ABBREVIATION.search(piece):
                continue
            start = self._used = position
            self._say(self._clean(piece), said)
        return said

    def _say(self, sentence: str, said: list[str]) -> None:
        if not sentence:
            return
        if self._said and self._said + len(sentence) > LIMIT_CHARS:
            said.append(MORE)
            self.closed = True
            return
        self._said += len(sentence)
        said.append(sentence)

    def feed(self, piece: str) -> list[str]:
        self._text += piece
        stop = _STOP.search(self._text)
        said = self._take(stop.start() if stop else len(self._text))
        return said

    def finish(self) -> list[str]:
        stop = _STOP.search(self._text)
        end = stop.start() if stop else len(self._text)
        said = self._take(end)
        if not self.closed and self._used < end:
            self._say(self._clean(self._text[self._used:end]), said)
            self._used = end
        self.closed = True
        return said

    @property
    def shown(self) -> str:
        """What can already be on the screen: everything but a proposal block."""
        block = re.search(r"```(?:json)?\s*\{\s*\"pluribus|\{\s*\"pluribus|```(?:json)?\s*\{?\s*$", self._text)
        return (self._text[: block.start()] if block else self._text).rstrip()
