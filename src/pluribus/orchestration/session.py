"""One demand from start to delivery: plan, steps, discussion, consensus.

The session knows nothing about how a package reaches an IA (assisted,
local MCP or API). It produces packages and accepts answers. Every package
passes the same gate before leaving: the user approves it (acknowledging any
sensitive data found), and only then can its text be released. An answer is
accepted only for a package that was released and is still open.

Everything lives in memory for this session only; nothing is written to disk
and nothing is written to the user's memory.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from typing import Callable, Mapping

from pluribus.intelligences.mechanisms import IntegrationMechanism, assessment
from pluribus.orchestration.answer import PROBLEM_NO_BLOCK, parse_answer
from pluribus.orchestration.brain import AreaLevel, BrainIndex
from pluribus.orchestration.consensus import ConsensusResult, ConsensusState, Verdict, Vote, parse_vote, tally
from pluribus.orchestration.plan import MAX_RESPONSE_CHARS, Plan, PlanParse, StepKind, parse_plan
from pluribus.orchestration.prompts import (
    IMAGE_MAKERS, ceo_prompt, plan_correction_prompt, review_prompt, revision_prompt, step_prompt,
)
from pluribus.orchestration.sensitive import SensitiveFinding, find_sensitive, same_value, sensitive_values
from pluribus.orchestration.usage import Spent

MAX_DEMAND_CHARS = 150_000   # with the attached files
MAX_IMAGE_BYTES = 20 * 1024 * 1024
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
IMAGE_PLACEHOLDER = "(Imagem gerada nesta etapa; ela faz parte da entrega.)"


EXTRA_IMAGE_PREFIX = "x"  # images the user added later get ids x1, x2...


def is_extra_image(image_id: str) -> bool:
    return image_id.startswith(EXTRA_IMAGE_PREFIX) and image_id[1:].isdigit()


def image_note(step_ids: tuple[str, ...]) -> str:
    """Tells the IA that images will be pasted right after the text (the user pastes them)."""
    labels = [f"adicionada pelo usuário ({image_id})" if is_extra_image(image_id) else image_id
              for image_id in step_ids]
    names = ", ".join(labels)
    plural = len(step_ids) > 1
    return (f"\n\nIMAGEM ANEXA\nA{'s' if plural else ''} imagem{'ns' if plural else ''} da{'s' if plural else ''} "
            f"etapa{'s' if plural else ''} {names} faz{'em' if plural else ''} parte deste pedido. "
            f"O usuário vai colá-la{'s' if plural else ''} logo depois deste texto. "
            "Considere o texto e a imagem juntos na sua resposta.")
DEFAULT_MAX_ROUNDS = 3


def seen_image_note(images: tuple[tuple[str, str], ...]) -> str:
    """For an IA that receives the images with the request. `images`: (id, what was asked)."""
    lines = "\n".join(f"- imagem-{image_id}.png: {about}" for image_id, about in images)
    return ("\n\nIMAGENS ANEXAS\nEstas imagens fazem parte da entrega e vão junto deste pedido. Olhe cada uma e considere texto e "
            "imagem juntos. Pedido que gerou cada uma:\n<<< imagens\n" + lines + "\n>>>\n"
            "Se a entrega for uma página HTML, use exatamente esses nomes no src: o Pluribus coloca as imagens.")


def unseen_image_note(images: tuple[tuple[str, str], ...]) -> str:
    """For an IA that answers by itself: it cannot see the images. `images`: (id, what was asked)."""
    lines = "\n".join(f"- imagem-{image_id}.png: {about}" for image_id, about in images)
    return ("\n\nIMAGENS DESTA ENTREGA\nElas já existem e vão junto, mas você não consegue vê-las aqui. Trabalhe com o texto e "
            "não reprove por causa disso. Pedido que gerou cada uma:\n<<< imagens\n" + lines + "\n>>>\n"
            "Se a entrega for uma página HTML, use exatamente esses nomes no src: o Pluribus coloca as imagens.")


def _check_png(image_png) -> None:
    if type(image_png) is not bytes or not image_png.startswith(_PNG_SIGNATURE):
        raise ValueError("A imagem precisa estar em PNG.")
    if len(image_png) > MAX_IMAGE_BYTES:
        raise ValueError("A imagem é grande demais.")


MAX_GUIDANCE_CHARS = 8_000
ROUNDS_AFTER_REOPENING = 2


class Phase(str, Enum):
    PLANNING = "planejamento"
    PLAN_REVIEW = "revisao_do_plano"
    EXECUTING = "execucao"
    DISCUSSION = "discussao"
    REVISION = "ajustes"
    DONE = "concluida"
    NO_CONSENSUS = "sem_consenso"
    CLOSED_BY_USER = "encerrada_pelo_usuario"  # the user approved the current version


FINISHED_PHASES = (Phase.DONE, Phase.NO_CONSENSUS, Phase.CLOSED_BY_USER)


class Purpose(str, Enum):
    PLAN = "plano"
    STEP = "etapa"
    REVIEW = "discussao"
    REVISION = "ajuste"


class SessionError(RuntimeError):
    """An action that the current state does not allow."""


class SensitiveDataNotAcknowledged(PermissionError):
    pass


class FileUnavailable(RuntimeError):
    def __init__(self, path: str) -> None:
        super().__init__(f"Não foi possível ler '{path}'. Retire o arquivo da etapa ou tente de novo.")
        self.path = path


@dataclass(frozen=True)
class Package:
    package_id: str
    purpose: Purpose
    platform_id: str
    text: str
    files: tuple[str, ...]
    findings: tuple[SensitiveFinding, ...]
    step_id: str | None = None
    round_number: int = 0
    approved: bool = False
    released: bool = False
    answered: bool = False
    images: tuple[str, ...] = ()  # step ids whose images the user pastes along with the text


@dataclass(frozen=True)
class BoardEntry:
    sequence: int
    purpose: Purpose
    platform_id: str
    text: str
    step_id: str | None = None
    round_number: int = 0
    verdict: Verdict | None = None
    image_png: bytes | None = None
    notes: str = ""      # what the IA said about its own work (from "observacoes")
    problem: str = ""    # when the answer block could not be read as agreed


@dataclass(frozen=True)
class FinalDelivery:
    artifact: str
    consensus_reached: bool
    result: ConsensusResult | None
    rounds: int
    board: tuple[BoardEntry, ...]
    images: tuple[tuple[str, bytes], ...] = ()  # (step_id, PNG) produced by image steps
    closed_by_user: bool = False                 # the user approved the version before consensus
    edited: bool = False


class DemandSession:
    def __init__(self, demand: str, team: Mapping[str, str], ceo_id: str, index: BrainIndex,
                 read_file: Callable[[str], str],
                 delivery: IntegrationMechanism = IntegrationMechanism.ASSISTED,
                 max_rounds: int = DEFAULT_MAX_ROUNDS, text_only: bool = False,
                 by_hand: tuple[str, ...] = ()) -> None:
        if type(demand) is not str or not demand.strip():
            raise ValueError("A demanda está vazia.")
        if len(demand) > MAX_DEMAND_CHARS:
            raise ValueError("A demanda é longa demais.")
        if not team:
            raise ValueError("O time está vazio.")
        if ceo_id not in team:
            raise ValueError("O CEO precisa fazer parte do time.")
        if type(max_rounds) is not int or max_rounds < 1:
            raise ValueError("max_rounds precisa ser um inteiro positivo.")
        blocked = [pid for pid in team if not assessment(pid, delivery).usable]
        if blocked:
            # Fail-closed: a platform without an approved delivery mechanism cannot take part.
            raise ValueError(f"Forma de entrega não permitida para: {', '.join(blocked)}")
        self.demand = demand.strip()
        self.team = dict(team)
        self.ceo_id = ceo_id
        self.index = index
        self.delivery = delivery
        self.max_rounds = max_rounds
        self.text_only = text_only is True   # an automatic demand (1.0)
        # Set by the app, for automatic demands: who generates images and who can look at them by itself.
        self.spent: list[Spent] = []             # tokens of each answer, in order
        self.advice: tuple[str, str] | None = None   # how to spend less: (analysis, leaner request)
        self.draws: tuple[str, ...] = ()        # the usual one first
        self.lessons: Callable[[str], str] = lambda _platform: ""      # what this IA already learned with the user
        self.trusts_brain = False       # the user opened the whole memory: what is in it does not stop a request
        # Only what is the user's stops a request: the prices and contacts an IA makes up for a page do not.
        self._private: set[str] = set()
        self._cleared: set[str] = set()         # the user already said these may go, in this demand
        self._own(self.demand)
        self.sees: frozenset[str] = frozenset()
        self.shows_images = not self.text_only   # False: the IAs that answer by themselves only know that images exist
        self.by_hand = tuple(pid for pid in by_hand if pid in self.team)   # of these, the user carries the requests
        self._revision_author: str | None = None
        self._read_file = read_file
        self.phase = Phase.PLANNING
        self.plan: Plan | None = None
        self.last_plan_parse: PlanParse | None = None
        self._packages: dict[str, Package] = {}
        self._counter = 0
        self._board: list[BoardEntry] = []
        self._selected: dict[str, list[str]] = {}
        self._pending: dict[str, list[str]] = {}
        self._results: dict[str, str] = {}
        self._images: dict[str, bytes] = {}
        self._extra_images: dict[str, bytes] = {}
        self.artifact: str | None = None
        self.round_number = 0
        self._votes: dict[int, dict[str, Vote]] = {}
        self.result: ConsensusResult | None = None
        self.guidance: list[tuple[int, str]] = []    # what the user asked after a delivery: (answers so far, text)
        self.edited = False                          # the delivery has the user's own hand

    # ----- packages and the release gate -------------------------------------------------
    @property
    def board(self) -> tuple[BoardEntry, ...]:
        return tuple(self._board)

    def packages(self) -> tuple[Package, ...]:
        """Every package of this demand, oldest first (read-only snapshot, used by the canvas)."""
        return tuple(self._packages.values())

    def package(self, package_id: str) -> Package:
        try:
            return self._packages[package_id]
        except KeyError:
            raise SessionError("Pacote desconhecido.") from None

    def _new_package(self, purpose: Purpose, platform_id: str, text: str, files: tuple[str, ...] = (),
                     step_id: str | None = None, images: tuple[str, ...] = ()) -> Package:
        self._counter += 1
        if images and not self.shows_images and not self.needs_the_app(platform_id, step_id):
            about = tuple((image_id, self._about_image(image_id)) for image_id in images)
            seen = platform_id in self.sees
            text += seen_image_note(about) if seen else unseen_image_note(about)
            images = images if seen else ()
        elif images:
            text += image_note(images)
        if purpose in (Purpose.PLAN, Purpose.STEP):
            text += self.lessons(platform_id)
        package = Package(f"p{self._counter}", purpose, platform_id, text, files, self.stops(text),
                          step_id, self.round_number, images=images)
        self._packages[package.package_id] = package
        return package

    def _own(self, *texts: str) -> None:
        for text in texts:
            self._private |= {same_value(value) for value in sensitive_values(text)}

    def stops(self, text: str) -> tuple[SensitiveFinding, ...]:
        """The user's sensitive data in a request, that they have not allowed yet."""
        own = self._private
        if not self.trusts_brain:           # the CEO sees the names of the documents
            names = "\n".join(f"{entry.path}\n{entry.title}" for entry in self.index.shareable())
            own = own | {same_value(value) for value in sensitive_values(names)}
        waiting = own - self._cleared
        return tuple(found for found in find_sensitive(text) if same_value(found.value) in waiting)

    def needs_the_app(self, platform_id: str, step_id: str | None) -> bool:
        """In an automatic demand: the user carries this one (Muse, and an image nobody here generates alone)."""
        return platform_id in self.by_hand or (self.is_image_step(step_id) and platform_id not in self.draws)

    def is_image_step(self, step_id: str | None) -> bool:
        return step_id is not None and self.plan is not None and self.plan.step(step_id).kind is StepKind.IMAGE

    def _about_image(self, image_id: str) -> str:
        if is_extra_image(image_id):
            return "adicionada pelo usuário"
        return " ".join(self.plan.step(image_id).task.split())[:600]

    def _open(self, purpose: Purpose, platform_id: str, step_id: str | None = None) -> Package | None:
        for package in self._packages.values():
            if (package.purpose is purpose and package.platform_id == platform_id and package.step_id == step_id
                    and package.round_number == self.round_number and not package.answered):
                return package
        return None

    def approve(self, package_id: str, acknowledge_sensitive: bool = False) -> Package:
        package = self.package(package_id)
        if package.answered:
            raise SessionError("Este pacote já foi respondido.")
        if package.findings and acknowledge_sensitive is not True:
            raise SensitiveDataNotAcknowledged("O pacote tem dados sensíveis; confirme antes de aprovar.")
        self._cleared |= {same_value(found.value) for found in package.findings if found.value}
        package = replace(package, approved=True)
        self._packages[package_id] = package
        return package

    def release(self, package_id: str) -> str:
        package = self.package(package_id)
        if not package.approved:
            raise SessionError("O pacote ainda não foi aprovado pelo usuário.")
        if package.answered:
            raise SessionError("Este pacote já foi respondido.")
        self._packages[package_id] = replace(package, released=True)
        return package.text

    def _accept(self, package_id: str, purpose: Purpose, text: str, allow_empty: bool = False) -> Package:
        package = self.package(package_id)
        if package.purpose is not purpose:
            raise SessionError("A resposta não corresponde a este pacote.")
        if not package.released:
            raise SessionError("Só é aceita resposta de um pacote que já foi liberado.")
        if package.answered:
            raise SessionError("Este pacote já foi respondido.")
        if type(text) is not str or (not text.strip() and not allow_empty):
            raise ValueError("A resposta está vazia.")
        if len(text) > MAX_RESPONSE_CHARS:
            raise ValueError("A resposta é grande demais.")
        package = replace(package, answered=True)
        self._packages[package_id] = package
        return package

    def _record(self, package: Package, text: str, verdict: Verdict | None = None,
                image_png: bytes | None = None, notes: str = "", problem: str = "") -> None:
        self._board.append(BoardEntry(len(self._board) + 1, package.purpose, package.platform_id, text.strip(),
                                      package.step_id, package.round_number, verdict, image_png, notes, problem))

    def _require(self, *phases: Phase) -> None:
        if self.phase not in phases:
            raise SessionError(f"Ação indisponível na fase '{self.phase.value}'.")

    # ----- planning ---------------------------------------------------------------------
    def request_plan(self, fresh: bool = False) -> Package:
        """The CEO request. After an unusable plan, a short correction for the same conversation,
        unless fresh=True (for example, when the user opened a new conversation with the CEO)."""
        self._require(Phase.PLANNING)
        if fresh:
            self._close_open_plan_requests()
        existing = self._open(Purpose.PLAN, self.ceo_id)
        if existing is not None:
            return existing
        if self.last_plan_parse is not None and not self.last_plan_parse.ok and not fresh:
            text = plan_correction_prompt(self.last_plan_parse.errors)
        else:
            text = ceo_prompt(self.demand, self.team, self.team[self.ceo_id], self.index.to_prompt_text(),
                              self.text_only, tuple(self.team[pid] for pid in self.by_hand),
                              tuple(self.team[pid] for pid in self.draws if pid in self.team))
        return self._new_package(Purpose.PLAN, self.ceo_id, text)

    def change_ceo(self, ceo_id: str) -> None:
        """The user may switch the CEO while no plan has been accepted yet."""
        self._require(Phase.PLANNING)
        if ceo_id not in self.team:
            raise ValueError("O CEO precisa fazer parte do time.")
        self._close_open_plan_requests()
        self.ceo_id = ceo_id
        self.last_plan_parse = None

    def welcome(self, members: Mapping[str, str]) -> None:
        """IAs that became available after the start: they can plan and take over a request."""
        self.team = {**self.team, **{pid: name for pid, name in members.items() if pid not in self.team}}

    def _close_open_plan_requests(self) -> None:
        """A replaced request to the CEO can no longer be answered."""
        for package_id, package in list(self._packages.items()):
            if package.purpose is Purpose.PLAN and not package.answered:
                self._packages[package_id] = replace(package, answered=True)

    def submit_plan(self, package_id: str, text: str) -> PlanParse:
        self._require(Phase.PLANNING)
        package = self._accept(package_id, Purpose.PLAN, text)
        self._record(package, text)
        parsed = parse_plan(text, self.team, self.index)
        if parsed.ok and self.text_only:
            parsed = self._automatic_plan(parsed)
        self.last_plan_parse = parsed
        if parsed.ok:
            self.plan = parsed.plan
            for step in parsed.plan.steps:
                self._selected[step.step_id] = list(step.files)
                self._pending[step.step_id] = list(step.confirm_files)
            self.phase = Phase.PLAN_REVIEW
        return parsed

    def _automatic_plan(self, parsed: PlanParse) -> PlanParse:
        """Images only by who makes them, and never as the last step (the discussion is about a text)."""
        plan = parsed.plan
        if all(step.kind is not StepKind.IMAGE for step in plan.steps):
            return parsed
        makers = [pid for pid in IMAGE_MAKERS if pid in self.team]
        if not makers:
            return PlanParse(None, ("Ninguém neste time gera imagens: não use etapas do tipo \"imagem\".",), parsed.warnings)
        if plan.step(plan.final_step).kind is StepKind.IMAGE:
            return PlanParse(None, ("A etapa final não pode ser a de imagem: termine com um texto ou uma página que a use.",),
                             parsed.warnings)
        alone = [pid for pid in self.draws if pid in self.team]

        def maker(step) -> str:
            asked = self.team[step.platform_id].split()[0].casefold() in self.demand.casefold()    # the user named it
            if step.platform_id in alone or step.platform_id in makers and (not alone or asked):
                return step.platform_id
            return alone[0] if alone else makers[0]
        steps = tuple(replace(step, platform_id=maker(step)) if step.kind is StepKind.IMAGE else step for step in plan.steps)
        return replace(parsed, plan=replace(plan, steps=steps))

    def skip_image(self, package_id: str) -> None:
        """The user goes on without the image of this step."""
        self._require(Phase.EXECUTING)
        package = self.package(package_id)
        if package.answered or package.step_id is None or self.plan.step(package.step_id).kind is not StepKind.IMAGE:
            raise SessionError("Este pedido não é de uma imagem em aberto.")
        self._packages[package_id] = replace(package, answered=True)
        text = "(O usuário decidiu seguir sem esta imagem.)"
        self._record(package, text)
        self._finish_step(package.step_id, text)

    def selected_files(self, step_id: str) -> tuple[str, ...]:
        return tuple(self._selected_for(step_id))

    def pending_confirmation(self, step_id: str) -> tuple[str, ...]:
        self._selected_for(step_id)
        return tuple(self._pending[step_id])

    def _selected_for(self, step_id: str) -> list[str]:
        if self.plan is None or step_id not in self._selected:
            raise SessionError("Etapa desconhecida.")
        return self._selected[step_id]

    def confirm_file(self, step_id: str, path: str) -> None:
        self._require(Phase.PLAN_REVIEW)
        selected = self._selected_for(step_id)
        if path not in self._pending[step_id]:
            raise SessionError("Este arquivo não aguarda confirmação nesta etapa.")
        self._pending[step_id].remove(path)
        selected.append(path)

    def remove_file(self, step_id: str, path: str) -> None:
        self._require(Phase.PLAN_REVIEW)
        selected = self._selected_for(step_id)
        if path in selected:
            selected.remove(path)
        elif path in self._pending[step_id]:
            self._pending[step_id].remove(path)
        else:
            raise SessionError("Este arquivo não está na etapa.")

    def add_file(self, step_id: str, path: str) -> None:
        """The user marks a file explicitly; LOCAL_ONLY areas can never be added."""
        self._require(Phase.PLAN_REVIEW)
        selected = self._selected_for(step_id)
        entry = self.index.get(path)
        if entry is None or not entry.shareable:
            raise PermissionError("Este arquivo está numa área que nunca sai do PC ou não existe no índice.")
        if path in self._pending[step_id]:
            self._pending[step_id].remove(path)
        if path not in selected:
            selected.append(path)

    def start_execution(self) -> None:
        self._require(Phase.PLAN_REVIEW)
        waiting = [step for step, paths in self._pending.items() if paths]
        if waiting:
            raise SessionError("Há arquivos aguardando sua confirmação: " + ", ".join(waiting))
        self.phase = Phase.EXECUTING

    # ----- execution ----------------------------------------------------------------------
    def ready_steps(self) -> tuple[str, ...]:
        if self.phase is not Phase.EXECUTING or self.plan is None:
            return ()
        return tuple(step.step_id for step in self.plan.steps
                     if step.step_id not in self._results and all(used in self._results for used in step.uses))

    def step_package(self, step_id: str) -> Package:
        self._require(Phase.EXECUTING)
        if step_id not in self.ready_steps():
            raise SessionError("Esta etapa ainda não pode começar.")
        step = self.plan.step(step_id)
        existing = self._open(Purpose.STEP, step.platform_id, step_id)
        if existing is not None:
            return existing
        files: list[tuple[str, str]] = []
        for path in self._selected[step_id]:
            entry = self.index.get(path)
            if entry is None or entry.level is AreaLevel.LOCAL_ONLY:
                raise PermissionError(f"'{path}' não pode sair do PC.")
            try:
                files.append((path, self._read_file(path)))
            except (OSError, UnicodeError, ValueError):
                # Fail-closed: the package is never built silently without a chosen file.
                raise FileUnavailable(path) from None
        if not self.trusts_brain:
            self._own(*(content for _, content in files))
        previous = [(used, self.team[self.plan.step(used).platform_id], self._results[used]) for used in step.uses]
        text = step_prompt(self.demand, step, files, previous)
        images = tuple(used for used in step.uses if used in self._images)
        return self._new_package(Purpose.STEP, step.platform_id, text, tuple(path for path, _ in files), step_id,
                                 images)

    def _all_images(self) -> tuple[str, ...]:
        """Images so far (plan order, then the ones the user added): reviewers judge text and image together."""
        return self.image_ids()

    def image_ids(self) -> tuple[str, ...]:
        from_steps = tuple(step.step_id for step in self.plan.steps if step.step_id in self._images) \
            if self.plan else ()
        return from_steps + tuple(self._extra_images)

    def image(self, step_id: str) -> bytes:
        try:
            return self._images.get(step_id) or self._extra_images[step_id]
        except KeyError:
            raise SessionError("Esta etapa não tem imagem.") from None

    def attach_image(self, image_png: bytes) -> str:
        """The user adds an image to the delivery (e.g. one that did not arrive in its step).

        Requests not yet sent are prepared again, so the image goes with them."""
        self._require(Phase.DISCUSSION, Phase.REVISION, *FINISHED_PHASES)
        _check_png(image_png)
        number = max((int(key.removeprefix(EXTRA_IMAGE_PREFIX)) for key in self._extra_images), default=0) + 1
        image_id = f"{EXTRA_IMAGE_PREFIX}{number}"
        self._extra_images[image_id] = image_png
        for package_id, package in list(self._packages.items()):
            if package.purpose in (Purpose.REVIEW, Purpose.REVISION) and not package.released \
                    and not package.answered:
                self._packages[package_id] = replace(package, answered=True)  # superseded, never sent
        return image_id

    def remove_file_from_step(self, step_id: str, path: str) -> None:
        """During execution, a file that could not be read may be taken out of a step not yet sent."""
        self._require(Phase.EXECUTING)
        selected = self._selected_for(step_id)
        if step_id in self._results or self._open(Purpose.STEP, self.plan.step(step_id).platform_id, step_id):
            raise SessionError("Esta etapa já foi preparada.")
        if path not in selected:
            raise SessionError("Este arquivo não está na etapa.")
        selected.remove(path)

    def submit_step(self, package_id: str, text: str, image_png: bytes | None = None) -> None:
        """A step answer: text, or a PNG image (image steps) with optional text."""
        self._require(Phase.EXECUTING)
        if image_png is not None:
            _check_png(image_png)
        package = self._accept(package_id, Purpose.STEP, text, allow_empty=image_png is not None)
        if text.strip():
            parsed = parse_answer(text)
            result, notes, problem = parsed.text, parsed.notes, parsed.problem
            if image_png is not None and problem == PROBLEM_NO_BLOCK:
                problem = ""  # an image with a caption: the text is the caption, no block expected
        else:
            result, notes, problem = IMAGE_PLACEHOLDER, "", ""
        self._record(package, result, image_png=image_png, notes=notes, problem=problem)
        if image_png is not None:
            self._images[package.step_id] = image_png
        self._finish_step(package.step_id, result)

    def _finish_step(self, step_id: str, result: str) -> None:
        self._results[step_id] = result
        if all(step.step_id in self._results for step in self.plan.steps):
            self.artifact = self._results[self.plan.final_step]
            self.round_number = 1
            self.phase = Phase.DISCUSSION

    def step_result(self, step_id: str) -> str | None:
        return self._results.get(step_id)

    # ----- discussion and consensus ----------------------------------------------------
    def _valid_votes(self) -> dict[str, Vote]:
        return {pid: vote for pid, vote in self._votes.get(self.round_number, {}).items()
                if vote.verdict is not Verdict.INDETERMINATE}

    def review_packages(self) -> tuple[Package, ...]:
        self._require(Phase.DISCUSSION)
        earlier = [(self.team[pid], vote) for pid, vote in self._votes.get(self.round_number - 1, {}).items()]
        packages = []
        for platform_id in self.plan.reviewers:
            if platform_id in self._valid_votes():
                continue
            existing = self._open(Purpose.REVIEW, platform_id)
            packages.append(existing or self._new_package(
                Purpose.REVIEW, platform_id, review_prompt(self.demand, self.artifact, self.round_number, earlier, self.wishes),
                images=self._all_images()))
        return tuple(packages)

    def submit_review(self, package_id: str, text: str) -> Vote:
        self._require(Phase.DISCUSSION)
        package = self._accept(package_id, Purpose.REVIEW, text)
        vote = parse_vote(text)
        self._record(package, text, vote.verdict)
        self._votes.setdefault(self.round_number, {})[package.platform_id] = vote
        self._settle_votes()
        return vote

    def _settle_votes(self) -> None:
        result = tally(self._votes.get(self.round_number, {}), self.plan.reviewers)
        self.result = result
        if result.state is ConsensusState.CONSENSUS:
            self.phase = Phase.DONE
        elif result.state is ConsensusState.NEEDS_REVISION:
            self.phase = Phase.REVISION if self.round_number < self.max_rounds else Phase.NO_CONSENSUS

    def revision_package(self) -> Package:
        self._require(Phase.REVISION)
        author = self._revision_author or self.plan.step(self.plan.final_step).platform_id
        existing = self._open(Purpose.REVISION, author)
        if existing is not None:
            return existing
        votes = [] if self.edited else \
            [(self.team[pid], vote) for pid, vote in self._votes.get(self.round_number, {}).items()]
        return self._new_package(Purpose.REVISION, author, revision_prompt(self.demand, self.artifact, votes, self.wishes),
                                 images=self._all_images())

    def submit_revision(self, package_id: str, text: str) -> None:
        self._require(Phase.REVISION)
        package = self._accept(package_id, Purpose.REVISION, text)
        parsed = parse_answer(text)
        self._record(package, parsed.text, notes=parsed.notes, problem=parsed.problem)
        self.artifact, self.edited = parsed.text, False
        self.round_number += 1
        self.result = None
        self.phase = Phase.DISCUSSION

    def votes(self, round_number: int | None = None) -> dict[str, Vote]:
        return dict(self._votes.get(self.round_number if round_number is None else round_number, {}))

    def close_by_user(self) -> None:
        """The user is the final authority: they may approve the current version and end the discussion."""
        self._require(Phase.DISCUSSION, Phase.REVISION)
        for package_id, package in list(self._packages.items()):
            if package.purpose in (Purpose.REVIEW, Purpose.REVISION) and not package.answered:
                self._packages[package_id] = replace(package, answered=True)  # late answers are refused
        self.phase = Phase.CLOSED_BY_USER

    # ----- after the delivery (1.0): the user has the last word ------------------------------
    @property
    def wishes(self) -> tuple[str, ...]:
        return tuple(text for _, text in self.guidance)

    def edit(self, text: str) -> None:
        """The user changed the delivery: their version is the final one."""
        self._require(*FINISHED_PHASES)
        text = text.strip()
        if not text:
            raise SessionError("A entrega não pode ficar vazia.")
        if text != self.artifact:
            self._private |= ({same_value(value) for value in sensitive_values(text)}
                              - {same_value(value) for value in sensitive_values(self.artifact or "")})
            self.artifact, self.edited, self.phase = text, True, Phase.CLOSED_BY_USER

    def reopen(self, guidance: str = "") -> None:
        """Back to the team: the author changes what was asked, or the team judges the version the user edited."""
        self._require(*FINISHED_PHASES)
        guidance = guidance.strip()
        if len(guidance) > MAX_GUIDANCE_CHARS:
            raise SessionError("O pedido de mudança é longo demais.")
        if not guidance and not self.edited and self.phase is not Phase.NO_CONSENSUS:
            raise SessionError("Escreva o que precisa mudar.")
        if guidance:
            self.guidance.append((len(self._board), guidance))
            self._own(guidance)
        self.max_rounds = self.round_number + ROUNDS_AFTER_REOPENING
        if guidance or not self.edited:
            self.phase = Phase.REVISION
        else:
            self.round_number += 1
            self.result, self.phase = None, Phase.DISCUSSION

    def replace_image(self, image_id: str, image_png: bytes) -> None:
        self._require(*FINISHED_PHASES)
        _check_png(image_png)
        self.image(image_id)
        (self._extra_images if image_id in self._extra_images else self._images)[image_id] = image_png

    def drop_image(self, image_id: str) -> None:
        self._require(*FINISHED_PHASES)
        self.image(image_id)
        self._images.pop(image_id, None)
        self._extra_images.pop(image_id, None)

    # ----- an IA that fails (1.0) ----------------------------------------------------------
    def substitute(self, package_id: str, platform_id: str) -> None:
        """Give an unanswered request to another member of the team; the old request is closed."""
        package = self.package(package_id)
        if package.answered:
            raise SessionError("Este pacote já foi respondido.")
        if platform_id not in self.team or platform_id == package.platform_id:
            raise ValueError("A substituta precisa ser outra IA do time.")
        if package.purpose is Purpose.PLAN:
            self.change_ceo(platform_id)
            return
        if package.purpose is Purpose.STEP:
            self._require(Phase.EXECUTING)
            steps = tuple(replace(step, platform_id=platform_id) if step.step_id == package.step_id else step
                          for step in self.plan.steps)
            self.plan = replace(self.plan, steps=steps)
        elif package.purpose is Purpose.REVIEW:
            self._require(Phase.DISCUSSION)
            if platform_id in self.plan.reviewers:
                raise SessionError("Esta IA já participa da discussão.")
            self.plan = replace(self.plan, reviewers=tuple(
                platform_id if pid == package.platform_id else pid for pid in self.plan.reviewers))
        else:
            self._require(Phase.REVISION)
            self._revision_author = platform_id
        self._packages[package_id] = replace(package, answered=True)

    def prepare_again(self, package_id: str) -> None:
        """Set aside a request not answered yet, to be written again (e.g. for an IA that cannot see its images)."""
        package = self.package(package_id)
        if not package.answered:
            self._packages[package_id] = replace(package, answered=True)

    def drop_reviewer(self, platform_id: str) -> None:
        """A reviewer that cannot answer leaves the discussion; the last one never does."""
        self._require(Phase.DISCUSSION)
        if platform_id not in self.plan.reviewers or len(self.plan.reviewers) < 2:
            raise SessionError("A discussão precisa de pelo menos um revisor.")
        self.plan = replace(self.plan, reviewers=tuple(p for p in self.plan.reviewers if p != platform_id))
        for package_id, package in list(self._packages.items()):
            if package.purpose is Purpose.REVIEW and package.platform_id == platform_id and not package.answered:
                self._packages[package_id] = replace(package, answered=True)
        self._votes.get(self.round_number, {}).pop(platform_id, None)
        self._settle_votes()

    # ----- delivery ---------------------------------------------------------------------
    def final(self) -> FinalDelivery:
        self._require(*FINISHED_PHASES)
        images = tuple((image_id, self.image(image_id)) for image_id in self.image_ids())
        return FinalDelivery(self.artifact, self.phase is Phase.DONE, self.result, self.round_number, self.board,
                             images, self.phase is Phase.CLOSED_BY_USER, self.edited)
