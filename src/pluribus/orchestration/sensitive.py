"""Local detector of sensitive data in a package before it leaves the PC.

It only warns: nothing is removed or rewritten, and nothing is sent. A finding
requires the user's explicit acknowledgement before the package is released.
"""

from __future__ import annotations

import re
from bisect import bisect_left
from dataclasses import dataclass, field
from enum import Enum
from typing import Collection


class SensitiveKind(str, Enum):
    CPF = "CPF"
    CNPJ = "CNPJ"
    EMAIL = "e-mail"
    PHONE = "telefone"
    MONEY = "valor em reais"
    SECRET = "senha ou chave de acesso"
    CARD = "cartão"
    RG = "RG"


@dataclass(frozen=True)
class SensitiveFinding:
    kind: SensitiveKind
    line: int
    masked: str
    value: str = field(default="", compare=False, repr=False)     # for the user's own screen; never stored


_CPF_FORMATTED = re.compile(r"(?<!\d)\d{3}\.\d{3}\.\d{3}-\d{2}(?!\d)")
_CNPJ_FORMATTED = re.compile(r"(?<!\d)\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}(?!\d)")
_DIGITS_11 = re.compile(r"(?<![\d.\-/])\d{11}(?![\d.\-/])")
_DIGITS_14 = re.compile(r"(?<![\d.\-/])\d{14}(?![\d.\-/])")
# Anchored at the start of the word and without going back: an image inside a page is one long "word".
_EMAIL = re.compile(r"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]++@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_PHONE = re.compile(r"(?:\+55\s?)?\(?\b\d{2}\)?[\s.]?9?\d{4}[\s.\-]\d{4}\b")
_MONEY = re.compile(r"R\$\s?\d[\d.]*(?:,\d{1,2})?")

_RG = re.compile(r"(?<![\d.])\d{1,2}\.\d{3}\.\d{3}-[\dXx](?!\w)")
_CARD = re.compile(r"(?<![\d.\-/])(?:[3-6]\d{3}|2[2-7]\d\d)(?:[ -]?\d{4}){2}[ -]?\d{1,4}(?![\d.\-/])|(?<![\d.\-/])3[47]\d\d[ -]?\d{6}[ -]?\d{5}(?![\d.\-/])")
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----(?:(?!-----)[\s\S])*+(?:-----END [A-Z ]*-----)?")
# Keys that say what they are by how they start.
_KEY = re.compile(r"(?<![A-Za-z0-9_-])(?:sk-[A-Za-z0-9_-]{20,}|sk_[A-Za-z0-9_]{24,}|(?:AKIA|ASIA)[A-Z0-9]{16}|gh[pousr]_[A-Za-z0-9]{30,}"
                  r"|github_pat_[A-Za-z0-9_]{30,}|glpat-[A-Za-z0-9_-]{20,}|xox[abprs]-[A-Za-z0-9-]{10,}|AIza[A-Za-z0-9_-]{35}|hf_[A-Za-z0-9]{30,}"
                  r"|eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]+)(?![A-Za-z0-9_-])")
# "senha: ..." counts only when what follows looks like one: "senha: string" or "password = input()" in a code is not a password.
_LABELLED = re.compile(r"(?<!\w)(?:senhas?|password|passwd|pwd|passphrase|api[ _-]?key|chave (?:da |de )?api|secret|client[ _-]secret|access[ _-]token|token|pin)"
                       r"[\"']?\s*(?:[:=]|\bé\b|\beh\b)\s*[\"']?([^\s\"',;]{4,200})", re.I)
_NOT_A_VALUE = re.compile(r"[(){}<>\[\]]|^\$|^(?:\d{1,3}[.,]?)$")


def _looks_secret(value: str) -> bool:
    return not _NOT_A_VALUE.search(value) and bool(re.search(r"\d", value) or re.search(r"[@#$%&*!?+=]", value.rstrip("!?")))


def _luhn(digits: str) -> bool:
    doubled = [int(digit) * (2 if place % 2 else 1) for place, digit in enumerate(reversed(digits))]
    return len(set(digits)) > 1 and sum(value - 9 if value > 9 else value for value in doubled) % 10 == 0


def _cpf_valid(digits: str) -> bool:
    if len(set(digits)) == 1:
        return False
    for size in (9, 10):
        total = sum(int(digits[i]) * (size + 1 - i) for i in range(size))
        if (total * 10 % 11) % 10 != int(digits[size]):
            return False
    return True


def _cnpj_valid(digits: str) -> bool:
    if len(set(digits)) == 1:
        return False
    for size, weights in ((12, (5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)),
                          (13, (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2))):
        remainder = sum(int(digits[i]) * weights[i] for i in range(size)) % 11
        if (0 if remainder < 2 else 11 - remainder) != int(digits[size]):
            return False
    return True


def _mask(value: str) -> str:
    visible = value[-2:] if len(value) > 4 else ""
    return "•" * max(len(value) - len(visible), 1) + visible


def _matches(text: str) -> list[tuple[SensitiveKind, re.Match]]:
    found: list[tuple[SensitiveKind, re.Match]] = []
    taken: list[tuple[int, int]] = []       # what was already matched, in order and never overlapping

    def add(kind: SensitiveKind, match: re.Match) -> None:
        start, end = match.span(match.lastindex or 0)
        at = bisect_left(taken, (start, end))
        if (at == 0 or taken[at - 1][1] <= start) and (at == len(taken) or taken[at][0] >= end):
            taken.insert(at, (start, end))
            found.append((kind, match))

    for pattern in (_PRIVATE_KEY, _KEY):
        for match in pattern.finditer(text):
            add(SensitiveKind.SECRET, match)
    for match in _LABELLED.finditer(text):
        if _looks_secret(match.group(1)):
            add(SensitiveKind.SECRET, match)
    for match in _CNPJ_FORMATTED.finditer(text):
        add(SensitiveKind.CNPJ, match)
    for match in _CPF_FORMATTED.finditer(text):
        add(SensitiveKind.CPF, match)
    for match in _DIGITS_14.finditer(text):
        if _cnpj_valid(match.group()):
            add(SensitiveKind.CNPJ, match)
    for match in _DIGITS_11.finditer(text):
        if _cpf_valid(match.group()):
            add(SensitiveKind.CPF, match)
    for match in _RG.finditer(text):
        add(SensitiveKind.RG, match)
    for match in _CARD.finditer(text):
        digits = re.sub(r"\D", "", match.group())
        if len(digits) in (13, 15, 16) and _luhn(digits):
            add(SensitiveKind.CARD, match)
    for match in _EMAIL.finditer(text):
        add(SensitiveKind.EMAIL, match)
    for match in _PHONE.finditer(text):
        add(SensitiveKind.PHONE, match)
    for match in _MONEY.finditer(text):
        add(SensitiveKind.MONEY, match)
    return found


def _value(match: re.Match) -> str:
    return match.group(match.lastindex or 0)


def find_sensitive(text: str, known: Collection[str] = ()) -> tuple[SensitiveFinding, ...]:
    """`known`: values already allowed to go (they came from a memory the user opened to the IAs)."""
    breaks = [match.start() for match in re.finditer("\n", text)]
    findings = [SensitiveFinding(kind, bisect_left(breaks, match.start()) + 1,
                                 "••••••" if kind is SensitiveKind.SECRET else _mask(_value(match)), _value(match))
                for kind, match in _matches(text) if _value(match) not in known]
    return tuple(sorted(findings, key=lambda item: item.line))


def same_value(value: str) -> str:
    """R$ 500,00 and R$500,00, or a phone with other punctuation, are the same."""
    if re.search(r"[A-Za-z]{2}", value) and not value.casefold().startswith("r$"):
        return value.casefold() if _EMAIL.fullmatch(value) else value          # a password: every letter counts
    return re.sub(r"\D", "", value) or value


def sensitive_values(text: str) -> frozenset[str]:
    return frozenset(_value(match) for _, match in _matches(text))
