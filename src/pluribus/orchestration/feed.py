"""The demand as a conversation (1.0): who said what to whom, in order. Reads the session, changes nothing."""

from __future__ import annotations

from pluribus.orchestration.consensus import Verdict, parse_vote
from pluribus.orchestration.session import FINISHED_PHASES, DemandSession, Purpose

USER, TEAM = "Você", "Time"
MAX_CHARS = 6_000
_VERDICTS = {Verdict.APPROVE: "Aprovo esta versão.", Verdict.REVISE: "Precisa de ajustes.",
             Verdict.REJECT: "Não aprovo esta versão.", Verdict.INDETERMINATE: "(o voto não pôde ser lido)"}


def _cut(text: str) -> str:
    text = text.strip()
    return text if len(text) <= MAX_CHARS else text[:MAX_CHARS].rstrip() + "…\n(o texto inteiro está em Demandas)"


def message(source: str, target: str, text: str) -> dict:
    return {"from": source, "to": target, "text": _cut(text), "mine": source == USER}


def receiver(session: DemandSession, purpose: Purpose, step_id: str | None) -> str:
    """Who the answer to this kind of request is for."""
    team, plan = session.team, session.plan
    if purpose is Purpose.PLAN or plan is None:
        return TEAM
    if purpose is Purpose.REVIEW:
        return team[session._revision_author or plan.step(plan.final_step).platform_id]
    reviewers = " e ".join(dict.fromkeys(team[pid] for pid in plan.reviewers)) or TEAM
    if purpose is Purpose.STEP:
        me = plan.step(step_id).platform_id
        users = dict.fromkeys(team[step.platform_id] for step in plan.steps
                              if step_id in step.uses and step.platform_id != me)
        return " e ".join(users) or (reviewers if step_id == plan.final_step else TEAM)
    return reviewers


def step_request(session: DemandSession, step_id: str) -> dict:
    step = session.plan.step(step_id)
    return message(f"{session.team[session.ceo_id]} (CEO)", session.team[step.platform_id], step.task)


def team_feed(session: DemandSession, current_step: str | None = None) -> list[dict]:
    """`current_step`: the step being done now; its request is already part of the conversation."""
    team, plan = session.team, session.plan
    ceo = f"{team[session.ceo_id]} (CEO)"
    feed = [message(USER, ceo, session.demand)]
    plans = [entry for entry in session.board if entry.purpose is Purpose.PLAN]
    wishes = list(session.guidance)
    for number, entry in enumerate(session.board):
        while wishes and wishes[0][0] <= number:
            feed.append(message(USER, TEAM, wishes.pop(0)[1]))
        name = team[entry.platform_id]
        if entry.purpose is Purpose.PLAN:
            if plan is None or entry is not plans[-1]:
                feed.append(message(ceo, TEAM, "(o plano veio com problemas; foi pedida uma correção)"))
                continue
            steps = "\n".join(f"{number}. {team[step.platform_id]}" for number, step in enumerate(plan.steps, 1))
            feed.append(message(ceo, TEAM, f"{plan.summary}\n\nQuem faz cada etapa:\n{steps}\nRevisão: "
                                           + ", ".join(team[pid] for pid in plan.reviewers)))
        elif entry.purpose is Purpose.STEP:
            feed.append(step_request(session, entry.step_id))
            said = message(name, receiver(session, entry.purpose, entry.step_id), entry.text or "(uma imagem)")
            if entry.step_id in session.image_ids():
                said |= {"image": entry.step_id, "text": "Aqui está a imagem."}
            feed.append(said)
        elif entry.purpose is Purpose.REVIEW:
            vote = parse_vote(entry.text)
            lines = [_VERDICTS[entry.verdict or Verdict.INDETERMINATE], *(f"• {item}" for item in vote.critiques),
                     *(f"→ {item}" for item in vote.suggestions)]
            feed.append(message(name, receiver(session, entry.purpose, None), "\n".join(lines)))
        else:
            feed.append(message(name, receiver(session, entry.purpose, None), f"Refiz com os ajustes:\n\n{entry.text}"))
    feed += [message(USER, TEAM, text) for _, text in wishes]
    if current_step is not None and plan is not None:
        feed.append(step_request(session, current_step))
    if session.phase in FINISHED_PHASES:
        feed.append(message(TEAM, USER, "Terminamos. A entrega está em Demandas."))
    return feed
