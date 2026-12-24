"""Draft of the note that records a finished demand (the user reviews and edits it before saving).

The note keeps the whole context, not only the result: the request, the plan, what
each step delivered (with the IA's own observations), every version discussed with
the votes, critiques and suggestions, how it ended, and the final delivery.
Requests are not copied: they repeat memory files the user already has; their
names are listed instead.

Images are referenced as (pluribus:imagem-N); when the note is saved, the images
whose reference is still in the text are written next to it and the references
become links to those files.
"""

from __future__ import annotations

from datetime import datetime

from pluribus.orchestration.consensus import Verdict
from pluribus.orchestration.session import FINISHED_PHASES, IMAGE_PLACEHOLDER, DemandSession, Purpose

_KIND = {"producao": "produção", "revisao": "revisão", "imagem": "imagem", "entrega": "entrega"}
_VERDICT = {Verdict.APPROVE: "aprovou", Verdict.REVISE: "pediu ajustes", Verdict.REJECT: "rejeitou",
            Verdict.INDETERMINATE: "voto ilegível"}
IMAGE_MARKER = "pluribus:imagem-{number}"


def image_marker(number: int) -> str:
    return IMAGE_MARKER.format(number=number)


def _result(final) -> str:
    if final.consensus_reached:
        return f"consenso do time em {final.rounds} rodada(s)"
    if final.edited:
        return f"versão editada por você, a partir da rodada {final.rounds}"
    if final.closed_by_user:
        return f"você aprovou a versão da rodada {final.rounds} e encerrou a discussão"
    return "sem consenso; a decisão ficou com você"


def note_title(session: DemandSession) -> str:
    first_line = session.demand.strip().splitlines()[0]
    return first_line if len(first_line) <= 80 else first_line[:79].rstrip() + "…"


def _block(text: str) -> list[str]:
    return [text.strip() or "(vazio)", ""]


def compose_note(session: DemandSession, when: datetime) -> str:
    if session.phase not in FINISHED_PHASES or session.plan is None:
        raise ValueError("A nota só é montada com a demanda concluída.")
    final = session.final()
    team = session.team
    plan = session.plan
    numbers = {step.step_id: n for n, step in enumerate(plan.steps, start=1)}
    image_numbers = {image_id: n for n, (image_id, _) in enumerate(final.images, start=1)}
    board = session.board

    lines = [f"# Demanda: {note_title(session)}", "",
             f"- Data: {when:%d/%m/%Y %H:%M}",
             f"- CEO: {team[session.ceo_id]}",
             f"- Resultado: {_result(final)}",
             "- Origem: Pluribus. Nota criada com a sua revisão e aprovação.", "",
             "## Pedido", "", session.demand.strip(), "",
             "## Plano", ""]
    if plan.summary:
        lines += [plan.summary, ""]
    for number, step in enumerate(plan.steps, start=1):
        lines.append(f"{number}. {team[step.platform_id]} · {_KIND.get(step.kind.value, step.kind.value)}: {step.task}")
    lines += ["", f"Discussão final: {', '.join(team[pid] for pid in plan.reviewers)}.", ""]

    lines += ["## Etapas", ""]
    for step in plan.steps:
        entry = next((e for e in board if e.purpose is Purpose.STEP and e.step_id == step.step_id), None)
        lines += [f"### Etapa {numbers[step.step_id]} · {team[step.platform_id]} · "
                  f"{_KIND.get(step.kind.value, step.kind.value)}", "", f"Tarefa: {step.task}", ""]
        files = session.selected_files(step.step_id)
        if files:
            lines += [f"Arquivos da memória usados: {', '.join(files)}", ""]
        if step.uses:
            lines += [f"Recebeu o resultado de: {', '.join(f'etapa {numbers[u]}' for u in step.uses)}", ""]
        if entry is None:
            lines += ["(sem resposta registrada)", ""]
            continue
        if step.step_id in image_numbers:
            n = image_numbers[step.step_id]
            lines += [f"![Imagem {n}, da etapa {numbers[step.step_id]}]({image_marker(n)})", ""]
        if entry.text and entry.text != IMAGE_PLACEHOLDER:
            lines += ["Resultado:", ""] + _block(entry.text)
        if entry.notes:
            lines += [f"Observações de {team[entry.platform_id]}:", ""] + _block(entry.notes)
        if entry.problem:
            lines += [f"Formato: {entry.problem}", ""]

    lines += ["## Discussão", ""]
    rounds = sorted({e.round_number for e in board if e.purpose in (Purpose.REVIEW, Purpose.REVISION)})
    if not rounds:
        lines += ["Sem discussão registrada.", ""]
    final_step = numbers[plan.final_step]
    for number in rounds:
        lines += [f"### Rodada {number}", ""]
        if number == 1:
            lines += [f"Versão em discussão: o resultado da etapa {final_step}.", ""]
        else:
            lines += [f"Versão em discussão: a nova versão da rodada {number - 1}.", ""]
        votes = session.votes(number)
        for entry in board:
            if entry.purpose is not Purpose.REVIEW or entry.round_number != number:
                continue
            vote = votes.get(entry.platform_id)
            verdict = _VERDICT[entry.verdict] if entry.verdict is not None else "votou"
            lines.append(f"- {team[entry.platform_id]} {verdict}.")
            if vote is not None:
                lines += [f"  - crítica: {item}" for item in vote.critiques]
                lines += [f"  - sugestão: {item}" for item in vote.suggestions]
        lines.append("")
        for entry in board:
            if entry.purpose is Purpose.REVISION and entry.round_number == number:
                lines += [f"Nova versão de {team[entry.platform_id]}:", ""] + _block(entry.text)
                if entry.notes:
                    lines += ["O que mudou, segundo o autor:", ""] + _block(entry.notes)
                if entry.problem:
                    lines += [f"Formato: {entry.problem}", ""]

    lines += ["## Encerramento", "", f"- {_result(final).capitalize()}.", ""]
    lines += ["## Entrega final", ""] + _block(final.artifact)
    if final.images:
        lines += ["## Imagens", ""]
        for image_id, _ in final.images:
            n = image_numbers[image_id]
            origin = f"da etapa {numbers[image_id]}" if image_id in numbers else "adicionada por você"
            lines.append(f"![Imagem {n}, {origin}]({image_marker(n)})")
        lines += ["", "As imagens são guardadas junto com esta nota, como arquivos novos na mesma pasta. "
                      "Apague a linha de uma imagem se não quiser guardá-la.", ""]
    lines += ["## Para revisar", "", "- [ ] Conferir esta nota e levar o que for útil para a pasta certa."]
    return "\n".join(lines)
