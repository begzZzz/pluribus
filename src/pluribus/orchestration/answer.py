"""Answers of steps and revisions come in a JSON block: {"entrega": "...", "observacoes": "..."}.

Why: the copy button of a code block copies only its content, so the user gets
the answer without the chat around it. Pluribus then turns the block back into
plain text ("engenharia reversa"): the post is never shown or passed on as code.

Nothing is lost: when the block is missing or broken, the text inside the block
(or the whole answer) is used as it came, and the problem is reported.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from pluribus.orchestration.plan import _FENCE

ANSWER_KEY = "entrega"
NOTES_KEY = "observacoes"
MAX_STARTS = 20       # places where the delivery may begin; an answer has one, or a few when it quotes the format
_LOOSE_DECODER = json.JSONDecoder(strict=False)  # chat answers often put real line breaks inside strings
_TRAILING_COMMA = re.compile(r",(\s*[}\]])")
_LOOSE_VALUE = re.compile(r'"entrega"\s*:\s*"(?P<value>.*?)"\s*(?:,\s*"observa[cç][oõ]es"\s*:|\}\s*$)',
                          re.DOTALL)
_ESCAPES = {"n": "\n", "t": "\t", "r": "", '"': '"', "\\": "\\", "/": "/"}

PROBLEM_NO_BLOCK = "A resposta veio sem o bloco JSON; o Pluribus usou o texto inteiro."
PROBLEM_BROKEN = "O bloco JSON veio com erro; o Pluribus usou o texto de dentro dele."


@dataclass(frozen=True)
class ParsedAnswer:
    text: str            # plain text of the delivery, ready for the next IA, the preview and the note
    notes: str = ""      # what the IA said about its own work (not part of the delivery)
    problem: str = ""    # empty when the block was read as agreed


def _loads(candidate: str):
    for attempt in (candidate, _TRAILING_COMMA.sub(r"\1", candidate)):
        try:
            value, end = _LOOSE_DECODER.raw_decode(attempt.strip())
        except (ValueError, RecursionError):
            continue
        return value
    return None


def _notes(value) -> str:
    if type(value) is str:
        return value.strip()
    if type(value) is list:
        return "\n".join(f"- {item.strip()}" for item in value if type(item) is str and item.strip())
    return ""


def _unescape(raw: str) -> str:
    def swap(match: re.Match) -> str:
        code = match.group(1)
        if code.startswith("u"):
            try:
                return chr(int(code[1:], 16))
            except ValueError:
                return match.group(0)
        return _ESCAPES.get(code, match.group(0))
    return re.sub(r"\\(u[0-9a-fA-F]{4}|.)", swap, raw)


def partial_text(raw: str) -> str:
    """What can already be read of an answer still being written ("" before the delivery begins)."""
    match = re.search(r'"entrega"\s*:\s*"((?:[^"\\]|\\.)*)', raw, re.DOTALL)
    return _unescape(match.group(1)) if match else ""


def _objects(text: str) -> list[str]:
    """Candidates: from where each delivery begins (last first), fenced blocks, then the answer itself when it is
    just the object. The first ones matter when the delivery has code blocks: their marks do not end the JSON."""
    starts = [match.start() for match in re.finditer(r'\{\s*"entrega"\s*:', text)][::-1]
    if len(starts) > MAX_STARTS:
        starts = starts[:MAX_STARTS] + starts[-1:]
    tail = text.rstrip()
    tail = tail[:-3].rstrip() if tail.endswith("```") else text
    candidates = [tail[start:] for start in starts]
    candidates += [match.group(1) for match in _FENCE.finditer(text)][::-1]
    stripped = text.strip()
    if stripped.startswith("{"):
        candidates.append(stripped)  # the user used the block's own copy button
    return candidates


def parse_answer(text: str) -> ParsedAnswer:
    if type(text) is not str:
        return ParsedAnswer("", problem=PROBLEM_NO_BLOCK)
    candidates = _objects(text)
    for candidate in candidates:
        value = _loads(candidate)
        if type(value) is dict and type(value.get(ANSWER_KEY)) is str and value[ANSWER_KEY].strip():
            return ParsedAnswer(value[ANSWER_KEY].strip(), _notes(value.get(NOTES_KEY)))
    for candidate in candidates:  # broken JSON: recover the value of "entrega" by hand
        match = _LOOSE_VALUE.search(candidate.strip())
        if match and match.group("value").strip():
            return ParsedAnswer(_unescape(match.group("value")).strip(), problem=PROBLEM_BROKEN)
    for candidate in candidates:
        if ANSWER_KEY in candidate and candidate.strip():
            return ParsedAnswer(candidate.strip(), problem=PROBLEM_BROKEN)
    return ParsedAnswer(text.strip(), problem=PROBLEM_NO_BLOCK)


def answer_format(notes_hint: str) -> str:
    """The closing instruction of step and revision requests."""
    return "\n".join([
        "Responda com um único bloco de código JSON, para o usuário copiar com o botão do próprio bloco:",
        "```json",
        '{"entrega": "o resultado completo, em texto normal, com \\n nas quebras de linha", '
        f'"observacoes": "{notes_hint}"}}',
        "```",
        'Em "entrega" vai só o resultado, sem comentários. Comentários vão em "observacoes".',
    ])
