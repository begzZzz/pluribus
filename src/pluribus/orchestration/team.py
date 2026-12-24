"""Who can take part in a demand, and who leads it as CEO.

The team is every platform whose delivery mechanism is permitted in the
mechanism map. The CEO is always chosen by the user; Pluribus only suggests.
A saved choice that is no longer valid is dropped, never replaced silently.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping

from pluribus.intelligences.mechanisms import IntegrationMechanism, assessment

# Product suggestion (user decision, 19/12/2026), in the user's own order.
RECOMMENDED_CEOS: tuple[tuple[str, str], ...] = (
    ("chatgpt", "Costuma ter uma visão ampla das situações."),
    ("claude", "Costuma entender bem o problema antes de propor a solução."),
)


@dataclass(frozen=True)
class CeoOption:
    platform_id: str
    name: str
    recommended: bool
    reason: str = ""


@dataclass(frozen=True)
class CeoChoice:
    platform_id: str | None
    problem: str | None = None


def build_team(platforms: Iterable[tuple[str, str]],
               delivery: IntegrationMechanism = IntegrationMechanism.ASSISTED) -> dict[str, str]:
    """(platform_id, display name) pairs -> team of those with a permitted delivery mechanism."""
    team: dict[str, str] = {}
    for platform_id, name in platforms:
        if platform_id not in team and assessment(platform_id, delivery).usable:
            team[platform_id] = name
    return team


def ceo_options(team: Mapping[str, str]) -> tuple[CeoOption, ...]:
    """Recommended CEOs first (in the suggested order), then the rest of the team."""
    reasons = dict(RECOMMENDED_CEOS)
    recommended = [CeoOption(pid, team[pid], True, reasons[pid]) for pid, _ in RECOMMENDED_CEOS if pid in team]
    others = [CeoOption(pid, name, False) for pid, name in team.items() if pid not in reasons]
    return tuple(recommended + others)


def resolve_ceo(saved: str | None, team: Mapping[str, str]) -> CeoChoice:
    if saved is None:
        return CeoChoice(None)
    if saved not in team:
        return CeoChoice(None, "A IA escolhida como CEO não está disponível agora. Escolha de novo.")
    return CeoChoice(saved)
