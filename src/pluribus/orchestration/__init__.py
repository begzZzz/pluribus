"""Orchestration core (0.6a): the brain organizes the work of a team of IAs.

Pure Python, with no transport: packages are prepared here and delivered by
another layer (assisted, local MCP or API). Nothing here sends anything.
"""

from .brain import AREA_LEVEL_LABELS, AreaLevel, BrainEntry, BrainIndex, build_brain_index
from .consensus import ConsensusResult, ConsensusState, Verdict, Vote, parse_vote, tally
from .plan import Plan, PlanParse, PlanStep, StepKind, parse_plan
from .sensitive import SensitiveFinding, SensitiveKind, find_sensitive
from .team import RECOMMENDED_CEOS, CeoChoice, CeoOption, build_team, ceo_options, resolve_ceo
from .session import (
    BoardEntry, DemandSession, FileUnavailable, FinalDelivery, Package, Phase, Purpose,
    SensitiveDataNotAcknowledged, SessionError,
)

from .views import describe_plan

__all__ = [
    "RECOMMENDED_CEOS", "CeoChoice", "CeoOption", "build_team", "ceo_options", "resolve_ceo", "describe_plan",
    "AREA_LEVEL_LABELS", "AreaLevel", "BoardEntry", "BrainEntry", "BrainIndex", "ConsensusResult",
    "ConsensusState", "DemandSession", "FileUnavailable", "FinalDelivery", "Package", "Phase", "Plan",
    "PlanParse", "PlanStep", "Purpose", "SensitiveDataNotAcknowledged", "SensitiveFinding", "SensitiveKind",
    "SessionError", "StepKind", "Verdict", "Vote", "build_brain_index", "find_sensitive", "parse_plan",
    "parse_vote", "tally",
]
