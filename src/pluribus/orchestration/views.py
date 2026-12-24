"""Plain-data description of a plan for the screen (QML gets dicts, never live objects).

Everything the user must decide is explicit: which files go to each step,
which ones wait for confirmation, and what the CEO suggested that was left out.
"""

from __future__ import annotations

from pluribus.orchestration.brain import AREA_LEVEL_LABELS
from pluribus.orchestration.plan import StepKind
from pluribus.orchestration.session import DemandSession, SessionError

STEP_KIND_LABELS = {
    StepKind.PRODUCE: "Produção",
    StepKind.REVIEW: "Revisão",
    StepKind.IMAGE: "Imagem",
    StepKind.DELIVER: "Entrega",
}


def _file(session: DemandSession, path: str, status: str) -> dict:
    entry = session.index.get(path)
    return {
        "path": path,
        "title": entry.title if entry else path,
        "area": entry.area_label if entry else "",
        "level": AREA_LEVEL_LABELS[entry.level] if entry else "",
        "status": status,  # "incluido" or "aguardando"
    }


def describe_plan(session: DemandSession) -> dict:
    if session.plan is None:
        raise SessionError("Ainda não há plano aceito.")
    plan = session.plan
    numbers = {step.step_id: number for number, step in enumerate(plan.steps, start=1)}
    steps = []
    for step in plan.steps:
        files = [_file(session, path, "incluido") for path in session.selected_files(step.step_id)]
        files += [_file(session, path, "aguardando") for path in session.pending_confirmation(step.step_id)]
        uses = [f"Etapa {numbers[used]} ({session.team[plan.step(used).platform_id]})" for used in step.uses]
        steps.append({
            "id": step.step_id,
            "number": numbers[step.step_id],
            "ia": session.team[step.platform_id],
            "kind": STEP_KIND_LABELS[step.kind],
            "task": step.task,
            "files": files,
            "uses": uses,
            "isFinal": step.step_id == plan.final_step,
            "done": session.step_result(step.step_id) is not None,
        })
    pending = sum(len(session.pending_confirmation(step.step_id)) for step in plan.steps)
    return {
        "ceo": session.team[session.ceo_id],
        "summary": plan.summary,
        "steps": steps,
        "reviewers": [session.team[pid] for pid in plan.reviewers],
        "warnings": list(session.last_plan_parse.warnings) if session.last_plan_parse else [],
        "pendingConfirmations": pending,
        "canStart": pending == 0,
    }
