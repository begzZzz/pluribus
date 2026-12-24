"""The CEO's plan: steps, which IA does each one and which files each one needs.

The CEO answers in a JSON block. Pluribus validates it strictly and never
trusts it: a step for an IA outside the team, a dependency on a later step or
a malformed block rejects the plan; a file outside the shareable index is
dropped with a warning (it is never sent).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import Enum
from typing import Mapping

from pluribus.orchestration.brain import AreaLevel, BrainIndex

PLAN_FORMAT_VERSION = 1
MAX_RESPONSE_CHARS = 200_000
MAX_STEPS = 12
MAX_TASK_CHARS = 4_000
MAX_FILES_PER_STEP = 20
_STEP_ID = re.compile(r"^[A-Za-z0-9_-]{1,20}$")
_FENCE = re.compile(r"```[A-Za-z]*[ \t]*\r?\n(.*?)```", re.DOTALL)
_TRAILING_COMMA = re.compile(r",(\s*[}\]])")


class StepKind(str, Enum):
    PRODUCE = "producao"
    REVIEW = "revisao"
    IMAGE = "imagem"
    DELIVER = "entrega"


@dataclass(frozen=True)
class PlanStep:
    step_id: str
    platform_id: str
    task: str
    kind: StepKind = StepKind.PRODUCE
    files: tuple[str, ...] = ()          # FREE files proposed by the CEO (included unless removed)
    confirm_files: tuple[str, ...] = ()  # CONFIRM files proposed by the CEO (need the user's mark)
    uses: tuple[str, ...] = ()           # earlier steps whose results this step receives


@dataclass(frozen=True)
class Plan:
    summary: str
    steps: tuple[PlanStep, ...]
    reviewers: tuple[str, ...]
    final_step: str

    def step(self, step_id: str) -> PlanStep:
        for step in self.steps:
            if step.step_id == step_id:
                return step
        raise KeyError(step_id)


@dataclass(frozen=True)
class PlanParse:
    plan: Plan | None
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.plan is not None


def _loads_tolerant(candidate: str):
    """Strict JSON first; then once more without trailing commas, a common slip in chat answers."""
    try:
        return json.loads(candidate)
    except (ValueError, RecursionError):
        pass
    try:
        return json.loads(_TRAILING_COMMA.sub(r"\1", candidate))
    except (ValueError, RecursionError):
        return None


def extract_json_object(text: str, required_key: str) -> dict | None:
    """The last JSON object in the text that has required_key (fenced blocks first)."""
    if required_key not in text:
        return None
    candidates = [match.group(1) for match in _FENCE.finditer(text)]
    for candidate in reversed(candidates):
        value = _loads_tolerant(candidate.strip())
        if type(value) is dict and required_key in value:
            return value
    decoder = json.JSONDecoder()
    found = None
    position = text.find("{")
    while position != -1:
        try:
            value, end = decoder.raw_decode(text, position)
        except ValueError:
            position = text.find("{", position + 1)
            continue
        except RecursionError:              # hundreds of open brackets in a row: not an answer
            position = text.find("{", position + 500)
            continue
        if type(value) is dict and required_key in value:
            found = value
        position = text.find("{", end)
    return found


def resolve_platform(value, team: Mapping[str, str]) -> str | None:
    """Accept the id or the display name, in any case ('Gemini', 'gemini'); anything else is None."""
    if type(value) is not str:
        return None
    wanted = value.strip().casefold()
    for platform_id, name in team.items():
        if wanted in (platform_id.casefold(), name.casefold()):
            return platform_id
    return None


def _strings(value, field: str, errors: list[str]) -> tuple[str, ...]:
    if value is None:
        return ()
    if type(value) is not list or any(type(item) is not str for item in value):
        errors.append(f"'{field}' precisa ser uma lista de textos.")
        return ()
    return tuple(item.strip() for item in value if item.strip())


def parse_plan(text: str, team: Mapping[str, str], index: BrainIndex) -> PlanParse:
    if type(text) is not str or not text.strip():
        return PlanParse(None, ("A resposta do CEO está vazia.",))
    if len(text) > MAX_RESPONSE_CHARS:
        return PlanParse(None, ("A resposta do CEO é grande demais para ser um plano.",))
    raw = extract_json_object(text, "etapas")
    if raw is None:
        return PlanParse(None, ("Não encontrei o plano em formato JSON na resposta do CEO.",))
    errors: list[str] = []
    warnings: list[str] = []
    version = raw.get("pluribus_plano", PLAN_FORMAT_VERSION)
    if version != PLAN_FORMAT_VERSION:
        errors.append("Versão do formato de plano desconhecida.")
    summary = raw.get("resumo", "")
    if type(summary) is not str:
        errors.append("'resumo' precisa ser texto.")
        summary = ""
    raw_steps = raw.get("etapas")
    if type(raw_steps) is not list or not raw_steps:
        errors.append("O plano não tem etapas.")
        raw_steps = []
    if len(raw_steps) > MAX_STEPS:
        errors.append(f"O plano tem mais de {MAX_STEPS} etapas.")
        raw_steps = []

    steps: list[PlanStep] = []
    seen_ids: set[str] = set()
    for number, item in enumerate(raw_steps, start=1):
        where = f"Etapa {number}"
        if type(item) is not dict:
            errors.append(f"{where}: formato inválido.")
            continue
        step_id = item.get("id")
        if type(step_id) is not str or not _STEP_ID.match(step_id):
            errors.append(f"{where}: identificador inválido.")
            continue
        if step_id in seen_ids:
            errors.append(f"{where}: identificador '{step_id}' repetido.")
            continue
        platform_id = resolve_platform(item.get("ia"), team)
        if platform_id is None:
            errors.append(f"{where}: a IA '{item.get('ia')}' não faz parte do time.")
        task = item.get("tarefa")
        if type(task) is not str or not task.strip():
            errors.append(f"{where}: tarefa vazia.")
            task = ""
        elif len(task) > MAX_TASK_CHARS:
            errors.append(f"{where}: tarefa longa demais.")
        try:
            kind = StepKind(item.get("tipo", StepKind.PRODUCE.value))
        except ValueError:
            warnings.append(f"{where}: tipo desconhecido, tratado como produção.")
            kind = StepKind.PRODUCE
        uses = _strings(item.get("usa"), f"{where}: usa", errors)
        for used in uses:
            if used not in seen_ids:
                errors.append(f"{where}: depende de '{used}', que não é uma etapa anterior.")
        free: list[str] = []
        confirm: list[str] = []
        for path in _strings(item.get("arquivos"), f"{where}: arquivos", errors):
            entry = index.get(path)
            if entry is None or not entry.shareable:
                warnings.append(f"{where}: arquivo '{path}' não está disponível e ficou de fora.")
            elif path in free or path in confirm:
                continue
            elif entry.level is AreaLevel.FREE:
                free.append(path)
            else:
                confirm.append(path)
        if len(free) + len(confirm) > MAX_FILES_PER_STEP:
            errors.append(f"{where}: arquivos demais para uma etapa.")
        seen_ids.add(step_id)
        steps.append(PlanStep(step_id, platform_id or "", task.strip(), kind,
                              tuple(free), tuple(confirm), uses))

    reviewers: list[str] = []
    for value in _strings(raw.get("revisores"), "revisores", errors) or tuple(team):
        platform_id = resolve_platform(value, team)
        if platform_id is None:
            warnings.append(f"Revisor '{value}' não faz parte do time e ficou de fora.")
        elif platform_id not in reviewers:
            reviewers.append(platform_id)
    if not reviewers:
        errors.append("O plano não tem revisores válidos.")

    final_step = raw.get("etapa_final", steps[-1].step_id if steps else "")
    if steps and (type(final_step) is not str or final_step not in seen_ids):
        errors.append("'etapa_final' não é uma etapa do plano.")

    if errors:
        return PlanParse(None, tuple(errors), tuple(warnings))
    return PlanParse(Plan(summary.strip(), tuple(steps), tuple(reviewers), final_step), (), tuple(warnings))
