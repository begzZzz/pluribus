"""Votes from the discussion round and the consensus rule.

Rule: consensus needs a valid vote from every reviewer, no rejection, and
approval from at least two thirds of them. A vote that cannot be read is
INDETERMINATE and blocks the conclusion (fail-closed): it is never counted
as approval.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Mapping

from pluribus.orchestration.plan import MAX_RESPONSE_CHARS, extract_json_object

MAX_ITEMS = 20
MAX_ITEM_CHARS = 1_000


class Verdict(str, Enum):
    APPROVE = "aprovar"
    REVISE = "ajustar"
    REJECT = "rejeitar"
    INDETERMINATE = "indeterminado"


_SYNONYMS = {
    "aprovar": Verdict.APPROVE, "aprovado": Verdict.APPROVE, "aprovo": Verdict.APPROVE,
    "ajustar": Verdict.REVISE, "ajustes": Verdict.REVISE, "revisar": Verdict.REVISE,
    "rejeitar": Verdict.REJECT, "rejeitado": Verdict.REJECT, "rejeito": Verdict.REJECT,
}


class ConsensusState(str, Enum):
    CONSENSUS = "consenso"
    NEEDS_REVISION = "precisa_ajustes"
    INCOMPLETE = "incompleto"


@dataclass(frozen=True)
class Vote:
    verdict: Verdict
    critiques: tuple[str, ...] = ()
    suggestions: tuple[str, ...] = ()


@dataclass(frozen=True)
class ConsensusResult:
    state: ConsensusState
    approvals: int
    required: int
    missing: tuple[str, ...] = ()
    indeterminate: tuple[str, ...] = ()
    rejections: tuple[str, ...] = ()


def _items(value) -> tuple[str, ...]:
    if type(value) is str:
        value = [value]
    if type(value) is not list:
        return ()
    items = [item.strip()[:MAX_ITEM_CHARS] for item in value if type(item) is str and item.strip()]
    return tuple(items[:MAX_ITEMS])


def parse_vote(text: str) -> Vote:
    if type(text) is not str or not text.strip() or len(text) > MAX_RESPONSE_CHARS:
        return Vote(Verdict.INDETERMINATE)
    raw = extract_json_object(text, "voto")
    if raw is None or type(raw.get("voto")) is not str:
        return Vote(Verdict.INDETERMINATE)
    verdict = _SYNONYMS.get(raw["voto"].strip().casefold(), Verdict.INDETERMINATE)
    return Vote(verdict, _items(raw.get("criticas")), _items(raw.get("sugestoes")))


def tally(votes: Mapping[str, Vote], reviewers: tuple[str, ...]) -> ConsensusResult:
    required = math.ceil(len(reviewers) * 2 / 3)
    missing = tuple(r for r in reviewers if r not in votes)
    indeterminate = tuple(r for r in reviewers if r in votes and votes[r].verdict is Verdict.INDETERMINATE)
    rejections = tuple(r for r in reviewers if r in votes and votes[r].verdict is Verdict.REJECT)
    approvals = sum(1 for r in reviewers if r in votes and votes[r].verdict is Verdict.APPROVE)
    if not reviewers or missing or indeterminate:
        state = ConsensusState.INCOMPLETE
    elif not rejections and approvals >= required:
        state = ConsensusState.CONSENSUS
    else:
        state = ConsensusState.NEEDS_REVISION
    return ConsensusResult(state, approvals, required, missing, indeterminate, rejections)
