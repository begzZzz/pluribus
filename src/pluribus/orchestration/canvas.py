"""The demand as a map (0.8b): blocks and arrows for the canvas of "Integrar IAs".

Pure Python and read-only: it only looks at a DemandSession and never changes it.
The screen gets plain dicts (never live objects). Positions are grid cells
(column, row); the screen decides the size of a cell. Nothing here is saved.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Iterable

from pluribus.orchestration.consensus import Verdict
from pluribus.orchestration.plan import Plan
from pluribus.orchestration.session import (
    FINISHED_PHASES, DemandSession, Package, Phase, Purpose,
)
from pluribus.orchestration.views import STEP_KIND_LABELS

DEMAND_ID = "demanda"
CEO_ID = "ceo"
DISCUSSION_ID = "discussao"
DELIVERY_ID = "entrega"
STEP_PREFIX = "etapa:"
SUMMARY_CHARS = 80


class NodeKind(str, Enum):
    DEMAND = "demanda"
    CEO = "ceo"
    STEP = "etapa"
    DISCUSSION = "discussao"
    DELIVERY = "entrega"


class NodeState(str, Enum):
    WAITING = "aguardando"               # cannot start yet
    READY = "pronta"                     # can start; no request prepared yet
    NEEDS_APPROVAL = "aguardando_aprovacao"
    SENSITIVE = "dado_sensivel"          # needs approval and has sensitive data
    APPROVED = "aprovado"                # approved, not released yet
    RELEASED = "liberado"                # released, waiting for the answer
    TAKEN = "pego_pela_ia"               # the IA took it through the extension
    DONE = "concluido"
    WARNING = "com_aviso"                # done, but something needs the user's eye


# Text shown with the color, so the state never depends on color alone.
STATE_LABELS = {
    NodeState.WAITING: "Aguardando",
    NodeState.READY: "Pronta para começar",
    NodeState.NEEDS_APPROVAL: "Espera sua aprovação",
    NodeState.SENSITIVE: "Dado sensível: confira",
    NodeState.APPROVED: "Aprovado",
    NodeState.RELEASED: "Liberado, aguardando resposta",
    NodeState.TAKEN: "A IA pegou o pedido",
    NodeState.DONE: "Concluído",
    NodeState.WARNING: "Concluído com aviso",
}


@dataclass(frozen=True)
class CanvasNode:
    node_id: str
    kind: NodeKind
    title: str
    subtitle: str
    state: NodeState
    column: int
    row: float
    platform_id: str | None = None
    step_id: str | None = None
    package_id: str | None = None   # the open request, when there is one
    files: int = 0                  # files that go with the step
    pending_files: int = 0          # files waiting for the user's mark
    has_image: bool = False
    detail: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.node_id, "kind": self.kind.value, "title": self.title, "subtitle": self.subtitle,
            "state": self.state.value, "stateLabel": STATE_LABELS[self.state], "column": self.column,
            "row": self.row, "platform": self.platform_id or "", "step": self.step_id or "",
            "package": self.package_id or "", "files": self.files, "pendingFiles": self.pending_files,
            "hasImage": self.has_image, "detail": self.detail,
        }


@dataclass(frozen=True)
class CanvasEdge:
    source: str
    target: str

    def to_dict(self) -> dict:
        return {"from": self.source, "to": self.target}


@dataclass(frozen=True)
class CanvasGraph:
    nodes: tuple[CanvasNode, ...]
    edges: tuple[CanvasEdge, ...]
    phase: Phase

    def node(self, node_id: str) -> CanvasNode:
        for node in self.nodes:
            if node.node_id == node_id:
                return node
        raise KeyError(node_id)

    def to_dict(self) -> dict:
        return {"phase": self.phase.value, "nodes": [node.to_dict() for node in self.nodes],
                "edges": [edge.to_dict() for edge in self.edges]}


def _short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= SUMMARY_CHARS else text[:SUMMARY_CHARS - 1].rstrip() + "…"


def _package_state(package: Package, taken: frozenset[str]) -> NodeState:
    if package.answered:
        return NodeState.DONE
    if package.released:
        return NodeState.TAKEN if package.package_id in taken else NodeState.RELEASED
    if package.approved:
        return NodeState.APPROVED
    return NodeState.SENSITIVE if package.findings else NodeState.NEEDS_APPROVAL


# When several requests are open at once (the discussion), the node shows the one that needs the user most.
_URGENCY = (NodeState.SENSITIVE, NodeState.NEEDS_APPROVAL, NodeState.APPROVED, NodeState.RELEASED,
            NodeState.TAKEN)


def _most_urgent(packages: Iterable[Package], taken: frozenset[str]) -> tuple[NodeState, Package] | None:
    found = [(_package_state(package, taken), package) for package in packages if not package.answered]
    if not found:
        return None
    return min(found, key=lambda item: _URGENCY.index(item[0]))


def _depths(plan: Plan) -> dict[str, int]:
    """Column offset of each step: one after the deepest step it uses (plans are validated acyclic)."""
    depth: dict[str, int] = {}
    remaining = list(plan.steps)
    while remaining:
        progressed = False
        for step in list(remaining):
            if all(used in depth for used in step.uses):
                depth[step.step_id] = 1 + max((depth[used] for used in step.uses), default=-1)
                remaining.remove(step)
                progressed = True
        if not progressed:  # defensive: never loop forever on a malformed plan
            for step in remaining:
                depth[step.step_id] = 0
            break
    return depth


def build_canvas(session: DemandSession, taken: Iterable[str] = ()) -> CanvasGraph:
    """The current state of a demand as blocks and arrows.

    taken: ids of packages the IA already took through the extension (known by the
    delivery layer, not by the session).
    """
    taken = frozenset(taken)
    packages = session.packages()
    problems = {entry.step_id for entry in session.board if entry.problem and entry.purpose is Purpose.STEP}
    plan = session.plan
    nodes: list[CanvasNode] = []
    edges: list[CanvasEdge] = []

    # ----- CEO and the plan request ---------------------------------------------------------
    if plan is not None:
        ceo_state, ceo_package, ceo_detail = NodeState.DONE, None, _short(plan.summary)
    else:
        urgent = _most_urgent((p for p in packages if p.purpose is Purpose.PLAN), taken)
        if urgent is not None:
            ceo_state, ceo_package = urgent[0], urgent[1].package_id
        else:
            ceo_state, ceo_package = NodeState.READY, None
        failed = session.last_plan_parse is not None and not session.last_plan_parse.ok
        ceo_detail = "O último plano veio com erro; o pedido de correção está pronto." if failed else ""
    ceo_name = session.team[session.ceo_id]

    # ----- steps ---------------------------------------------------------------------------
    step_nodes: list[CanvasNode] = []
    last_step_column = 1
    if plan is not None:
        depth = _depths(plan)
        ready = set(session.ready_steps())
        images = set(session.image_ids())
        per_column: dict[int, int] = {}
        for step in plan.steps:
            column = 2 + depth[step.step_id]
            row = per_column.get(column, 0)
            per_column[column] = row + 1
            last_step_column = max(last_step_column, column)
            step_packages = [p for p in packages if p.purpose is Purpose.STEP and p.step_id == step.step_id]
            urgent = _most_urgent(step_packages, taken)
            if session.step_result(step.step_id) is not None:
                state = NodeState.WARNING if step.step_id in problems else NodeState.DONE
                package_id = None
            elif urgent is not None:
                state, package_id = urgent[0], urgent[1].package_id
            else:
                state = NodeState.READY if step.step_id in ready else NodeState.WAITING
                package_id = None
            step_nodes.append(CanvasNode(
                STEP_PREFIX + step.step_id, NodeKind.STEP, f"{step.step_id} · {session.team[step.platform_id]}",
                STEP_KIND_LABELS[step.kind], state, column, float(row), step.platform_id, step.step_id, package_id,
                files=len(session.selected_files(step.step_id)),
                pending_files=len(session.pending_confirmation(step.step_id)),
                has_image=step.step_id in images, detail=_short(step.task)))
        tallest = max(per_column.values(), default=1)
    else:
        tallest = 1
    middle = (tallest - 1) / 2

    nodes.append(CanvasNode(DEMAND_ID, NodeKind.DEMAND, "Demanda", _short(session.demand), NodeState.DONE,
                            0, middle))
    nodes.append(CanvasNode(CEO_ID, NodeKind.CEO, f"CEO · {ceo_name}", "Plano", ceo_state, 1, middle,
                            session.ceo_id, package_id=ceo_package, detail=ceo_detail))
    edges.append(CanvasEdge(DEMAND_ID, CEO_ID))
    nodes.extend(step_nodes)

    if plan is None:
        return CanvasGraph(tuple(nodes), tuple(edges), session.phase)

    # ----- arrows between steps ------------------------------------------------------------
    used_by_others = {used for step in plan.steps for used in step.uses}
    for step in plan.steps:
        if not step.uses:
            edges.append(CanvasEdge(CEO_ID, STEP_PREFIX + step.step_id))
        for used in step.uses:
            edges.append(CanvasEdge(STEP_PREFIX + used, STEP_PREFIX + step.step_id))

    # ----- discussion ----------------------------------------------------------------------
    phase = session.phase
    reviewers = len(plan.reviewers)
    valid_votes = sum(1 for vote in session.votes().values() if vote.verdict is not Verdict.INDETERMINATE)
    discussion_package = None
    if phase in (Phase.PLAN_REVIEW, Phase.EXECUTING):
        discussion_state, subtitle = NodeState.WAITING, f"{reviewers} revisores"
    elif phase is Phase.DISCUSSION:
        open_reviews = [p for p in packages if p.purpose is Purpose.REVIEW and p.round_number == session.round_number]
        urgent = _most_urgent(open_reviews, taken)
        if urgent is not None:
            discussion_state, discussion_package = urgent[0], urgent[1].package_id
        else:
            discussion_state = NodeState.READY
        subtitle = f"Rodada {session.round_number} · {valid_votes} de {reviewers} votos"
    elif phase is Phase.REVISION:
        urgent = _most_urgent((p for p in packages if p.purpose is Purpose.REVISION
                               and p.round_number == session.round_number), taken)
        if urgent is not None:
            discussion_state, discussion_package = urgent[0], urgent[1].package_id
        else:
            discussion_state = NodeState.READY
        subtitle = f"Ajustes depois da rodada {session.round_number}"
    elif phase is Phase.NO_CONSENSUS:
        discussion_state, subtitle = NodeState.WARNING, f"Sem consenso em {session.round_number} rodadas"
    elif phase is Phase.CLOSED_BY_USER:
        discussion_state, subtitle = NodeState.DONE, "Você aprovou a versão"
    else:
        discussion_state, subtitle = NodeState.DONE, f"Consenso na rodada {session.round_number}"

    discussion_column = last_step_column + 1
    nodes.append(CanvasNode(DISCUSSION_ID, NodeKind.DISCUSSION, "Discussão", subtitle, discussion_state,
                            discussion_column, middle, package_id=discussion_package))
    for step in plan.steps:
        if step.step_id not in used_by_others or step.step_id == plan.final_step:
            edges.append(CanvasEdge(STEP_PREFIX + step.step_id, DISCUSSION_ID))

    finished = phase in FINISHED_PHASES
    delivery_state = (NodeState.WARNING if phase is Phase.NO_CONSENSUS else NodeState.DONE) if finished \
        else NodeState.WAITING
    nodes.append(CanvasNode(DELIVERY_ID, NodeKind.DELIVERY, "Entrega final",
                            f"Feita por {session.team[plan.step(plan.final_step).platform_id]}", delivery_state,
                            discussion_column + 1, middle))
    edges.append(CanvasEdge(DISCUSSION_ID, DELIVERY_ID))
    return CanvasGraph(tuple(nodes), tuple(edges), phase)
