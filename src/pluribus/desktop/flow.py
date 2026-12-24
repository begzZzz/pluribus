"""Bridge between a DemandSession (with assisted delivery) and the Demandas screen.

The screen shows one thing to do at a time: write the demand, approve and
send the current package, wait for the copied answer, review the plan, or
read the final delivery. Every package still goes through the session's gate
(approve, then release); this bridge never skips it.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Callable, Mapping

from PySide6.QtCore import Property, QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QClipboard, QImage
from PySide6.QtQuick import QQuickImageProvider

from pluribus.bridge.outbox import McpOutbox, OutboxError, OutboxItem
from pluribus.desktop import copied_image
from pluribus.desktop.attachments import AttachmentError, as_material, read_attachment
from pluribus.desktop.downloads import DownloadWatch, made_by_an_ia
from pluribus.desktop.screen_text import for_screen
from pluribus.desktop.assisted import (
    OWN_FORMAT, AssistedDelivery, CapturedAnswer, copy_protected, copy_protected_png, instruction,
    submit_answer,
)
from pluribus.memory import MemoryService
from pluribus.memory.inbox_note import (
    NoteRefused, SensitiveNoteNotAcknowledged, note_findings, planned_name, save_note,
)
from pluribus.orchestration.answer import partial_text
from pluribus.orchestration.feed import receiver, team_feed
from pluribus.orchestration.page import find_site, site_title
from pluribus.orchestration.prompts import IMAGE_MAKERS
from pluribus.orchestration.note import compose_note, note_title
from pluribus.orchestration import (
    AreaLevel, AREA_LEVEL_LABELS, BrainIndex, DemandSession, FileUnavailable, Phase, Purpose,
    SensitiveDataNotAcknowledged, SessionError, build_brain_index, ceo_options, describe_plan, resolve_ceo,
)
from pluribus.orchestration.history import DemandStore, HistoryError, new_id, session_to_dict
from pluribus.orchestration.consensus import Verdict, parse_vote
from pluribus.orchestration.plan import StepKind
from pluribus.orchestration.sensitive import find_sensitive
from pluribus.orchestration.session import FINISHED_PHASES, is_extra_image
from pluribus.orchestration.usage import ADVICE, Spent, account, advice_prompt, parse_advice, tokens

log = logging.getLogger(__name__)
tempos = logging.getLogger("pluribus.tempos")      # only durations, never text
tempos.setLevel(logging.INFO)
EXCERPT_CHARS = 220
AUTO_ROUNDS = 2          # each round spends the user's plan
TRIES_PER_IA = 2         # then another IA takes over
PHASE_LABELS = {
    Phase.PLANNING: "Planejamento com o CEO",
    Phase.PLAN_REVIEW: "Revisão do plano",
    Phase.EXECUTING: "Etapas em execução",
    Phase.DISCUSSION: "Discussão do time",
    Phase.REVISION: "Ajustes pedidos pelo time",
    Phase.DONE: "Concluída com consenso",
    Phase.NO_CONSENSUS: "Concluída sem consenso",
    Phase.CLOSED_BY_USER: "Concluída: você aprovou a versão",
}
PURPOSE_LABELS = {
    Purpose.PLAN: "Plano",
    Purpose.STEP: "Etapa",
    Purpose.REVIEW: "Discussão",
    Purpose.REVISION: "Ajuste",
}
VERDICT_LABELS = {
    Verdict.APPROVE: "aprovou",
    Verdict.REVISE: "pediu ajustes",
    Verdict.REJECT: "rejeitou",
    Verdict.INDETERMINATE: "voto ilegível",
}


@dataclass
class FlowContext:
    """What the bridge needs from the window, as plain callables (easy to fake in tests)."""
    memory: Callable[[], MemoryService]
    area_levels: Callable[[], Mapping[str, AreaLevel]]
    team: Callable[[], dict[str, str]]
    saved_ceo: Callable[[], str | None]
    save_ceo: Callable[[str], None]
    open_app: Callable[[str], tuple[bool, str]]
    clock: Callable[[], datetime] = datetime.now
    # 0.7: requests for Claude may go through the Claude Desktop extension, when the user chose it.
    outbox: McpOutbox | None = None
    claude_delivery: Callable[[], str] = lambda: "assisted"
    extension_ready: Callable[[], bool] = lambda: False  # the local bridge is listening
    # 1.0: the command-line IAs answer by themselves; demands are kept on this PC.
    ai: "object | None" = None                             # AiService
    store: DemandStore | None = None
    lessons: Callable[[str], str] = lambda _platform: ""        # what an IA learned with the user, for its requests
    choose_files: Callable[[], list[str]] = lambda: []
    choose_image: Callable[[], str] = lambda: ""
    downloads: Callable[[], Path | None] = lambda: None    # where the browser leaves what the user downloads
    brain_open: Callable[[], bool] = lambda: False         # the user let the IAs read the whole memory
    keep: Callable[[str, str], None] | None = None         # "Salvar no cérebro": (content, origin)
    run_page: Callable[[str, dict, dict], str] | None = None    # (title, files, images) -> "" or a problem
    save_page: Callable[[str, dict, dict], str] | None = None   # (title, files, images) -> message
    to_terminal: Callable[..., str] | None = None               # delivery_project() -> message


REDRAW = "imagem_refeita"      # in the spending: an image made again after the delivery


def _excerpt(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= EXCERPT_CHARS else flat[: EXCERPT_CHARS - 1].rstrip() + "…"


class FlowBridge(QObject):
    stateChanged = Signal()

    def __init__(self, context: FlowContext, clipboard: QClipboard, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._context = context
        self._clipboard = clipboard
        self.session: DemandSession | None = None
        self.delivery: AssistedDelivery | None = None
        self.index: BrainIndex | None = None
        self._current_id: str | None = None
        self._waiting = False
        self._instruction = ""
        self._error = ""
        self._notice = ""
        self._blocked_file: tuple[str, str] | None = None  # (step_id, path) that could not be read
        self._generation = 0  # changes with every demand, so QML never shows a cached image of an older one
        self._note_draft: str | None = None   # note being reviewed (only after the demand is done)
        self._note_when: datetime | None = None
        self._saved_note = ""                 # memory-relative path of the note saved for this demand
        self._via_extension = False           # the request waiting now was released to the Claude Desktop extension
        self._extension_taken = False         # ...and the extension really took it (reported by the bridge)
        # ----- automatic demands (1.0) -----
        self._auto = False                    # the IAs answer by themselves in this demand
        self._left_out: set[str] = set()      # IAs without a command line that the user took out of the team
        self._request = None                  # the AiRequest in progress
        self._drawn: bytes | None = None
        self._used: tuple[int, int, int] | None = None
        self._advising = None                 # the question about saving, in progress
        self._advice_problem = ""
        self._began, self._written = 0.0, ""  # the answer being written now
        self._clock = QTimer(self)            # the screen shows that the work goes on, once a second
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self.progressChanged)
        self._paused = ""                     # why the automatic work stopped ("" = it did not)
        self._tries: dict[tuple, int] = {}
        self._downloaded = ""                  # a new image in Downloads that no IA signed: waits for a click
        self._watch = DownloadWatch(context.downloads, self)
        self._watch.arrived.connect(self._on_download)
        self._warned_image = ""
        self._drawing_again = None             # (request, image to replace or "")
        self._no_image: set[str] = set()        # could not make an image in this demand
        self._attachments: list[tuple[str, str]] = []
        self._demand_id = ""
        self._created = ""
        self._finished_at = ""
        self._stored = None
        self._history: list | None = None     # read when the start screen needs it
        outbox = context.outbox
        if outbox is not None:
            outbox.on_taken = self._on_extension_taken
            outbox.on_answer = self._on_extension_answer
        self._state: dict = {}
        self._rebuild()

    progressChanged = Signal()
    demandStarted = Signal()
    adviceReady = Signal(str, str)       # the CEO's analysis of the spending, or a problem

    def _get_progress(self) -> dict:
        """How the request in progress is going: seconds, what was written so far and in words."""
        if self._request is None:
            return {"seconds": 0, "status": "", "text": "", "slow": False}
        seconds = int(time.monotonic() - self._began)
        spent = f"{seconds} s" if seconds < 60 else f"{seconds // 60} min {seconds % 60:02d} s"
        size = f"{len(self._written):,}".replace(",", ".")
        drawing = self._current_id is not None and self._is_image(self.session.package(self._current_id))
        status = f"Escrevendo · {size} caracteres · {spent}" if self._written else f"Gerando a imagem há {spent}" if drawing \
            else f"Trabalhando há {spent}"
        return {"seconds": seconds, "status": status, "text": for_screen(partial_text(self._written)), "slow": seconds >= 180}

    progress = Property("QVariantMap", _get_progress, notify=progressChanged)

    def team_messages(self) -> list:
        """The demand as a conversation between the IAs."""
        session = self.session
        if session is None:
            return []
        package = session.package(self._current_id) if self._current_id is not None else None
        feed = team_feed(session, package.step_id if package is not None and package.purpose is Purpose.STEP else None)
        return [said | {"text": for_screen(said["text"])} | ({"image": self._image_url(said["image"])} if "image" in said else {})
                for said in feed]

    def team_live(self) -> list:
        """Who is writing now, to whom, and what is already written."""
        if self._request is None or self.session is None or self._current_id is None:
            return []
        package, progress = self.session.package(self._current_id), self._get_progress()
        return [{"from": self.session.team[package.platform_id],
                 "to": receiver(self.session, package.purpose, package.step_id),
                 "status": progress["status"], "text": progress["text"]}]

    teamMessages = Property("QVariantList", team_messages, notify=stateChanged)
    teamLive = Property("QVariantList", team_live, notify=progressChanged)

    def _on_piece(self, text: str) -> None:
        self._written += text                 # shown at the next second

    motionChanged = Signal()
    _reduce_motion = False

    def set_reduce_motion(self, value: bool) -> None:
        self._reduce_motion = bool(value)
        self.motionChanged.emit()

    reduceMotion = Property(bool, lambda self: self._reduce_motion, notify=motionChanged)

    # ----- images (served to QML by FlowImageProvider) -------------------------------------
    def _image_url(self, step_id: str) -> str:
        return f"image://pluribus/{self._generation}/{step_id}"

    def image_bytes(self, image_id: str) -> bytes | None:
        """PNG of 'generation/step_id' from the current demand; None for anything else."""
        generation, _, step_id = image_id.partition("/")
        if self.session is None or generation != str(self._generation):
            return None
        try:
            return self.session.image(step_id)
        except SessionError:
            return None

    # ----- summary for the home screen ("Demanda agora" and the roles on the IA cards) -----
    def summary(self) -> dict:
        state = self._state
        team = self._context.team()
        session = self.session
        roles: dict[str, list[str]] = {}
        if session is None:
            ceo = resolve_ceo(self._context.saved_ceo(), team).platform_id
            if ceo:
                roles[ceo] = ["CEO"]
            return {"active": False, "roles": {pid: " · ".join(r) for pid, r in roles.items()}}
        roles[session.ceo_id] = ["CEO"]
        total = done = 0
        if session.plan is not None:
            for number, step in enumerate(session.plan.steps, start=1):
                roles.setdefault(step.platform_id, []).append(f"Etapa {number}")
                total += 1
                done += session.step_result(step.step_id) is not None
            for reviewer in session.plan.reviewers:
                roles.setdefault(reviewer, [])
                if not roles[reviewer]:
                    roles[reviewer].append("Revisão")
        stage = state.get("stage")
        ia = (state.get("package") or {}).get("ia", "")
        final = state.get("final") or {}
        status = {
            "running": f"{ia} está trabalhando.",
            "waiting": f"Aguardando a resposta de {ia}.",
            "package": f"Sua vez: levar o pedido ao app do {ia} e trazer a resposta." if state.get("byHand")
                       else f"Sua vez: aprovar o pedido para {ia}.",
            "plan": "Sua vez: revisar o plano do CEO.",
            "blocked": "Um arquivo não pôde ser lido. Abra a demanda para decidir.",
            "final": "Entrega pronta para você conferir." if final.get("consensus") or final.get("closedByUser")
                     else "O time não chegou a consenso: a decisão é sua.",
            "note": "Sua vez: revisar a nota para o cérebro.",
        }.get(stage, "")
        return {"active": True, "id": self._demand_id, "auto": self._auto, "paused": self._paused,
                "site": bool(final.get("page")), "usage": self.usage_text(), "finished": stage in ("final", "note"), "demand": _excerpt(session.demand)[:140],
                "phase": state.get("phase", ""), "status": status, "done": done, "total": total,
                "yourTurn": stage in ("package", "plan", "blocked", "final", "note"),
                "roles": {pid: " · ".join(r) for pid, r in roles.items() if r}}

    def _step_number(self, step_id: str) -> int:
        """Position of the step in the plan; 0 for an image the user added later."""
        steps = [s.step_id for s in self.session.plan.steps]
        return steps.index(step_id) + 1 if step_id in steps else 0

    def _image_label(self, image_id: str) -> str:
        number = self._step_number(image_id)
        return f"imagem da etapa {number}" if number else "imagem adicionada por você"

    # ----- state for QML -------------------------------------------------------------------
    def _get_state(self) -> dict:
        return self._state

    state = Property("QVariantMap", _get_state, notify=stateChanged)

    def _rebuild(self) -> None:
        waits = (self._waiting and self._current_id is not None and self.session is not None
                 and self._is_image(self.session.package(self._current_id)))
        if waits:
            self._watch.arm()
        else:
            self._watch.cancel()
            self._downloaded = ""
        self._state = self._compute()
        self._store()
        self.stateChanged.emit()
        self.progressChanged.emit()

    def _compute(self) -> dict:
        team = self._context.team()
        saved = resolve_ceo(self._context.saved_ceo(), team)
        memory = self._context.memory()
        state = {
            "stage": "start",
            "phase": "",
            "error": self._error,
            "notice": self._notice,
            "team": list(team.values()),
            "ceoOptions": [{"id": o.platform_id, "name": o.name, "recommended": o.recommended, "reason": o.reason}
                           for o in ceo_options(team)],
            "selectedCeo": saved.platform_id or "",
            "ceoProblem": saved.problem or "",
            "memoryConfigured": memory.configured,
            "brainOpen": self._context.brain_open(),
            "shareableCount": len(self.index.shareable()) if self.index else self._shareable_count(memory),
            "package": None, "waiting": False, "instruction": "",
            "plan": None, "planErrors": [], "board": [], "steps": [], "votes": [],
            "final": None, "blockedFile": None, "demand": "", "ceo": "", "round": 0,
            "current": None,  # the version under discussion, for a preview before the end
            "viaExtension": False, "extensionTaken": False, "useExtension": False, "sendsAlone": False,
            "canAutomate": bool(self._auto_team()), "automaticTeam": list(self._auto_team().values()),
            "byHandTeam": [{"id": pid, "name": name, "chosen": pid not in self._left_out}
                           for pid, name in self._by_hand_team().items()],
            "byHand": False, "canPassOn": False, "canSkipImage": False,
            "auto": self._auto, "paused": self._paused, "busy": self._request is not None,
            "attachments": [name for name, _ in self._attachments],
            "history": [], "canKeep": self._context.keep is not None and memory.configured,
        }
        session = self.session
        if session is None:
            state["history"] = self._history_items()
            return state
        if self._auto:
            state["team"] = list(session.team.values())
        state.update(demand=for_screen(session.demand), ceo=session.team[session.ceo_id],
                     phase=PHASE_LABELS[session.phase], round=session.round_number)
        state["board"] = [self._board_item(entry) for entry in reversed(session.board)]
        if session.plan is not None:
            state["steps"] = [{"number": n, "ia": session.team[step.platform_id], "kind": step.kind.value,
                               "done": session.step_result(step.step_id) is not None}
                              for n, step in enumerate(session.plan.steps, start=1)]
            state["votes"] = [{"ia": session.team[pid], "verdict": VERDICT_LABELS[vote.verdict]}
                              for pid, vote in session.votes().items()]
        if session.last_plan_parse is not None and not session.last_plan_parse.ok:
            state["planErrors"] = list(session.last_plan_parse.errors)
        if self._blocked_file is not None:
            step_id, path = self._blocked_file
            state["blockedFile"] = {"step": step_id, "path": path}
        if session.phase in FINISHED_PHASES:
            final = session.final()
            state["stage"] = "final"
            state["final"] = {"artifact": for_screen(final.artifact), "consensus": final.consensus_reached,
                              "closedByUser": final.closed_by_user, "edited": final.edited,
                              "open": self._still_open(),
                              "drawers": [{"id": pid, "name": self._context.team().get(pid, pid)} for pid in self._drawers()],
                              "drawing": self._drawing_again is not None,
                              "rounds": final.rounds, "images": len(final.images),
                              "imageList": [{"step": step_id, "number": self._step_number(step_id),
                                             "label": self._image_label(step_id),
                                             "url": self._image_url(step_id)} for step_id, _ in final.images],
                              "author": session.team[session.plan.step(session.plan.final_step).platform_id],
                              "savedNote": self._saved_note, "usage": self._usage_state(),
                              "page": self._context.run_page is not None and find_site(final.artifact) is not None,
                              "siteFiles": len(find_site(final.artifact) or ()),
                              "canContinue": self._context.to_terminal is not None,
                              "canSaveNote": memory.configured and memory.inbox_folder() is not None}
            if self._note_draft is not None:
                state["stage"] = "note"
                state["note"] = {
                    "text": self._note_draft,
                    "path": planned_name(memory, note_title(session), self._note_when) or "",
                    "findings": [{"kind": f.kind.value, "line": f.line, "masked": f.value or f.masked}
                                 for f in note_findings(self._note_draft)],
                }
            return state
        if session.phase in (Phase.DISCUSSION, Phase.REVISION) and session.artifact is not None:
            images = list(session.image_ids())
            state["current"] = {"artifact": for_screen(session.artifact), "round": session.round_number,
                                "page": self._context.run_page is not None and find_site(session.artifact) is not None,
                                "imageList": [{"step": step_id, "number": self._step_number(step_id),
                                               "label": self._image_label(step_id),
                                               "url": self._image_url(step_id)} for step_id in images]}
        if session.phase is Phase.PLAN_REVIEW:
            state["stage"] = "plan"
            state["plan"] = describe_plan(session)
            return state
        if self._current_id is not None:
            package = session.package(self._current_id)
            state["stage"] = "running" if self._request is not None else "waiting" if self._waiting else "package"
            state["waiting"] = self._waiting
            state["instruction"] = self._instruction
            state["package"] = self._package_item(package)
            state["viaExtension"] = self._waiting and self._via_extension
            state["extensionTaken"] = self._waiting and self._via_extension and self._extension_taken
            state["useExtension"] = self._uses_extension(package.platform_id)
            # In an automatic demand the approval sends the request at once, without copy and paste.
            state["sendsAlone"] = (self._auto and self._goes_alone(package))
            state["byHand"] = self._auto and self._by_user(package)
            state["isImage"] = self._is_image(package)
            state["downloaded"] = Path(self._downloaded).name if self._downloaded else ""
            other = self._pass_on_to(package) if state["byHand"] else None
            state["passOnTo"] = session.team[other] if other else ""
            state["passOnAlone"] = bool(other) and (not self._is_image(package) or other in session.draws)
            state["canSkipImage"] = state["byHand"] and self._is_image(package)
            state["canPassOn"] = state["byHand"] and self._pass_on_to(package) is not None
        else:
            state["stage"] = "blocked"
        return state

    # ----- the tokens (1.0) ---------------------------------------------------------------------
    def _spent_label(self, entry: Spent) -> str:
        if entry.purpose == Purpose.STEP.value and entry.step_id and self._step_number(entry.step_id):
            return f"Etapa {self._step_number(entry.step_id)}"
        if entry.purpose == REDRAW:
            return "Imagem refeita"
        label = PURPOSE_LABELS[Purpose(entry.purpose)]
        return f"{label} · rodada {entry.round_number}" if entry.purpose in (Purpose.REVIEW.value, Purpose.REVISION.value) else label

    def usage_text(self) -> str:
        """One line for the assistant; "" when nothing was measured."""
        total = account(self.session.spent) if self.session is not None else None
        if total is None:
            return ""
        parts = ", ".join(f"{self.session.team.get(pid, pid)} {tokens(number)}" for pid, number in total.by_ia)
        images = f", mais {total.images} {'imagem' if total.images == 1 else 'imagens'}" if total.images else ""
        return f"Gasto: {tokens(total.total)} tokens ({parts}){images}."

    def _usage_state(self) -> dict | None:
        session = self.session
        total = account(session.spent)
        if total is None:
            return None
        carried = sum(1 for p in session.packages() if p.answered and p.released
                      and p.package_id not in {entry.package_id for entry in session.spent})
        missing = total.unknown + carried
        notes = [f"Lidos {tokens(total.read)}" + (f", dos quais {tokens(total.cached)} reaproveitados" if total.cached else "")
                 + f" · escritos {tokens(total.written)}"]
        if total.images:
            notes.append(f"{total.images} {'imagem gerada' if total.images == 1 else 'imagens geradas'}: a IA não informa esse custo")
        if total.wasted:
            notes.append(f"{tokens(total.wasted)} em respostas que se perderam")
        if missing:
            notes.append(f"{missing} {'resposta ficou' if missing == 1 else 'respostas ficaram'} fora da conta, sem número informado")
        most = max((entry.total for entry in session.spent), default=0) or 1
        advice = [entry for entry in session.spent if entry.purpose == ADVICE]
        return {"total": tokens(total.total), "notes": " · ".join(notes),
                "byIa": [{"name": session.team.get(pid, pid), "tokens": tokens(number)} for pid, number in total.by_ia],
                "steps": [{"label": self._spent_label(entry), "ia": session.team.get(entry.platform_id, entry.platform_id),
                           "tokens": "não informado" if entry.read is None else tokens(entry.total),
                           "share": entry.total / most, "failed": entry.failed} for entry in session.spent if entry.purpose != ADVICE],
                "canAdvise": self._adviser() is not None and self._advising is None,
                "advising": self._advising is not None, "problem": self._advice_problem,
                "advice": session.advice[0] if session.advice else "", "lean": session.advice[1] if session.advice else "",
                "adviceCost": tokens(sum(entry.total for entry in advice)) if advice else ""}

    def _adviser(self) -> str | None:
        """The CEO of the demand, or the best one left when it does not answer by itself."""
        ai = self._context.ai
        if ai is None or self.session is None:
            return None
        return self.session.ceo_id if self.session.ceo_id in ai.usable() else ai.choose(self.session.demand)

    def _spend(self, purpose: str, platform_id: str, sent: int, used, failed: bool, package=None) -> None:
        read, cached, written = used or (None, 0, 0)
        if failed and used is None:
            return                          # the program never got to answer
        self.session.spent.append(Spent(
            package.package_id if package else "", purpose, platform_id, package.step_id if package else None,
            package.round_number if package else 0, read, cached, written, sent,
            package is not None and self._is_image(package), failed))

    @Slot(result=str)
    def optimize(self) -> str:
        """Ask the CEO how this demand could spend less. "" = asked; otherwise, why not."""
        session = self.session
        total = account(session.spent) if self.finished else None
        if total is None:
            return "Não há gasto medido para analisar nesta demanda."
        if self._advising is not None:
            return "O CEO já está analisando o gasto."
        adviser = self._adviser()
        prompt = advice_prompt(session.demand, session.team, [
            (self._spent_label(entry), entry) for entry in session.spent if entry.purpose != ADVICE], total, session.final().rounds)
        request = self._context.ai.ask(adviser, prompt) if adviser else None
        if request is None:
            return "Nenhuma IA pode responder agora."
        self._advising, self._advice_problem, used = request, "", []
        request.used.connect(lambda *numbers: used.append(numbers))
        request.done.connect(lambda answer, problem: self._advised(request, adviser, len(prompt), used, answer, problem))
        self._rebuild()
        return ""

    @property
    def adviser_name(self) -> str:
        adviser = self._adviser()
        return self.session.team.get(adviser, "") or self._context.team().get(adviser, "") if adviser else ""

    def _advised(self, request, adviser: str, sent: int, used: list, answer: str, problem: str) -> None:
        if request is not self._advising:
            return
        self._advising = None
        self._spend(ADVICE, adviser, sent, used[-1] if used else None, bool(problem))
        if problem:
            self._advice_problem = f"Não foi possível analisar: {problem}"
        else:
            self.session.advice = parse_advice(answer)
        self._rebuild()
        self.adviceReady.emit("" if problem else self.session.advice[0], self._advice_problem)

    def _stop_advice(self) -> None:
        request, self._advising, self._advice_problem = self._advising, None, ""
        if request is not None:
            request.cancel()
            self.adviceReady.emit("", "A análise do gasto parou, porque a demanda saiu da tela.")

    @Slot()
    def useLeanRequest(self) -> None:
        """The CEO's leaner request goes to the clipboard: the user decides when to use it."""
        if self.session is not None and self.session.advice and self.session.advice[1]:
            self._clipboard.setText(self.session.advice[1])
            self._notice = "Pedido copiado. Cole numa nova demanda quando quiser."
            self._rebuild()

    def _shareable_count(self, memory: MemoryService) -> int:
        if not memory.configured:
            return 0
        levels = self._context.area_levels()
        return sum(1 for document in memory.documents()
                   if levels.get(document.category, AreaLevel.LOCAL_ONLY) is not AreaLevel.LOCAL_ONLY)

    def _board_item(self, entry) -> dict:
        session = self.session
        label = PURPOSE_LABELS[entry.purpose]
        if entry.purpose is Purpose.STEP and session.plan is not None:
            label = f"Etapa {[s.step_id for s in session.plan.steps].index(entry.step_id) + 1}"
        elif entry.purpose in (Purpose.REVIEW, Purpose.REVISION):
            label = f"{label} · rodada {entry.round_number}"
        text = entry.text
        if entry.purpose is Purpose.PLAN:
            plans = [item for item in session.board if item.purpose is Purpose.PLAN]
            if session.plan is not None and entry is plans[-1]:
                text = f"{session.plan.summary or 'Plano aceito'} ({len(session.plan.steps)} etapas)"
            else:
                text = "Plano não pôde ser usado; foi pedida uma correção."
        elif entry.purpose is Purpose.REVIEW:
            vote = parse_vote(entry.text)
            text = ("Críticas: " + "; ".join(vote.critiques)) if vote.critiques else "Sem críticas."
        has_image = entry.image_png is not None and entry.step_id is not None
        return {"sequence": entry.sequence, "ia": session.team[entry.platform_id], "label": label,
                "excerpt": _excerpt(text), "image": has_image,
                "notes": _excerpt(entry.notes) if entry.notes else "",
                "problem": entry.problem,
                "imageUrl": self._image_url(entry.step_id) if has_image else "",
                "verdict": VERDICT_LABELS[entry.verdict] if entry.verdict is not None else ""}

    def _package_item(self, package) -> dict:
        session = self.session
        kind = None
        title = PURPOSE_LABELS[package.purpose]
        if package.purpose is Purpose.STEP and session.plan is not None:
            step = session.plan.step(package.step_id)
            kind = step.kind
            title = f"Etapa {[s.step_id for s in session.plan.steps].index(step.step_id) + 1}: {step.task}"
        elif package.purpose is Purpose.PLAN:
            title = "Pedido de plano ao CEO"
        elif package.purpose is Purpose.REVIEW:
            title = f"Discussão · rodada {package.round_number}"
        elif package.purpose is Purpose.REVISION:
            title = f"Ajuste da entrega · rodada {package.round_number}"
        files = []
        for path in package.files:
            entry = self.index.get(path) if self.index else None
            files.append({"path": path, "title": entry.title if entry else path,
                          "level": AREA_LEVEL_LABELS[entry.level] if entry else ""})
        return {
            "id": package.package_id,
            "ia": session.team[package.platform_id],
            "title": title,
            "isImage": kind is StepKind.IMAGE,
            "isStep": package.purpose is Purpose.STEP,
            "files": files,
            "findings": [{"kind": kind, "value": value} for kind, value in dict.fromkeys(
                (f.kind.value, f.value or f.masked) for f in package.findings)],
            "text": for_screen(package.text),
            "chars": len(package.text),
            "words": len(package.text.split()),
            "approved": package.approved,
            "images": [{"step": step_id, "number": self._step_number(step_id), "label": self._image_label(step_id),
                        "url": self._image_url(step_id)} for step_id in package.images],
        }

    # ----- advancing ------------------------------------------------------------------------
    def _advance(self) -> None:
        """Pick the next package the user has to approve, according to the phase."""
        session = self.session
        self._withdraw_extension()
        self._current_id = None
        self._waiting = False
        self._instruction = ""
        if session is None:
            return
        try:
            if session.phase is Phase.PLANNING:
                self._current_id = session.request_plan().package_id
            elif session.phase is Phase.EXECUTING:
                ready = self._ready_steps()
                if ready:
                    self._current_id = session.step_package(ready[0]).package_id
                    self._blocked_file = None
            elif session.phase is Phase.DISCUSSION:
                packages = sorted(session.review_packages(), key=lambda p: self._auto and self._by_user(p))
                if packages:
                    self._current_id = packages[0].package_id
            elif session.phase is Phase.REVISION:
                self._current_id = session.revision_package().package_id
        except FileUnavailable as error:
            ready = self._ready_steps()
            self._blocked_file = (ready[0], error.path) if ready else None
            self._error = str(error)

    def _ready_steps(self) -> list[str]:
        """In an automatic demand, what depends on the user comes after everything the others can do."""
        session = self.session
        return sorted(session.ready_steps(),
                      key=lambda step: self._auto and session.needs_the_app(session.plan.step(step).platform_id, step))

    def _by_user(self, package) -> bool:
        """The user carries this request: an IA without a command line, or an image to be generated."""
        return self.session.needs_the_app(package.platform_id, package.step_id)

    def _goes_alone(self, package) -> bool:
        """The command line does it all: Muse, images nobody generates here and images the IA cannot see need the user."""
        return (package.platform_id in self._auto_team() and not self._by_user(package)
                and (not package.images or package.platform_id in self.session.sees))

    def _equip(self) -> None:
        """What the IAs of this PC can do with images, now."""
        ai, session = self._context.ai, self.session
        if ai is None or session is None:
            return
        session.trusts_brain = self._context.brain_open()
        session.draws = tuple(pid for pid in ai.drawers() if pid in session.team and pid not in self._no_image)
        session.sees = frozenset(pid for pid in session.team if ai.sees(pid))

    def _is_image(self, package) -> bool:
        return package.step_id is not None and self.session.plan.step(package.step_id).kind is StepKind.IMAGE

    def _on_answered(self, answer: CapturedAnswer, result) -> None:
        self._error = ""
        self._notice = f"Resposta de {self.session.team[self.session.package(answer.package_id).platform_id]} recebida."
        if self.session.phase is Phase.PLANNING and self.session.last_plan_parse is not None \
                and not self.session.last_plan_parse.ok:
            self._notice = "O plano veio com problemas; o Pluribus preparou um pedido de correção."
        last = self.session.board[-1] if self.session.board else None
        if last is not None and last.problem:
            self._notice += " " + last.problem + " Confira no quadro."
        self._advance()
        self._drive()
        self._rebuild()

    def _on_ignored(self, message: str) -> None:
        self._notice = ""
        self._error = message
        self._rebuild()

    def _on_failed(self, package_id: str, message: str) -> None:
        self._error = message
        self._advance()
        self._rebuild()

    # ----- slots ------------------------------------------------------------------------------
    @Slot(str)
    def chooseCeo(self, platform_id: str) -> None:
        team = self._context.team()
        if platform_id not in team:
            return
        self._context.save_ceo(platform_id)
        if self.session is not None and self.session.phase is Phase.PLANNING and not self._waiting:
            self.session.change_ceo(platform_id)
            self._advance()
        self._rebuild()

    @Slot(str)
    def startDemand(self, text: str) -> None:
        """Assisted: the user takes each request to the official apps."""
        self._start(text, automatic=False)

    @Slot(str)
    def startAutomatic(self, text: str) -> None:
        """The command-line IAs plan, work and discuss by themselves."""
        self._start(text, automatic=True)

    def _start(self, text: str, automatic: bool) -> None:
        self._error = ""
        self._notice = ""
        self._stop_request()
        self._stop_advice()
        self._stop_drawing()
        team = self._auto_team() if automatic else self._context.team()
        ceo = resolve_ceo(self._context.saved_ceo(), team).platform_id    # in an automatic one, never by hand
        by_hand = {pid: name for pid, name in self._by_hand_team().items() if pid not in self._left_out} \
            if automatic and team else {}
        if automatic:
            if not team:
                self._error = ("Nenhuma IA de linha de comando está pronta neste PC. "
                               "Use o modo assistido ou confira em Inteligências.")
                self._rebuild()
                return
            ceo = ceo or self._context.ai.choose(text)
        if ceo is None:
            self._error = "Escolha quem será o CEO antes de começar."
            self._rebuild()
            return
        memory = self._context.memory()
        levels = self._context.area_levels()
        self.index = build_brain_index(memory, levels) if memory.configured else BrainIndex(())
        try:
            text = text.strip()
            if text:
                text += as_material(self._attachments)
            self.session = DemandSession(text, {**team, **by_hand}, ceo, self.index, memory.read, text_only=automatic,
                                         by_hand=tuple(by_hand),
                                         **({"max_rounds": AUTO_ROUNDS} if automatic else {}))
        except ValueError as error:
            self.session = None
            self._error = str(error)
            self._rebuild()
            return
        self._attachments = []
        self.session.lessons = self._context.lessons
        if automatic:
            self._equip()
        now = self._context.clock()
        self._demand_id, self._created = new_id(now), now.isoformat(timespec="seconds")
        self._finished_at = self._saved_note = ""
        self._note_draft = None
        self._auto, self._paused, self._tries = automatic, "", {}
        self._no_image = set()
        self._attach_delivery()
        self._blocked_file = None
        self._advance()
        self._drive()
        self._rebuild()
        self.demandStarted.emit()

    def _drop_delivery(self) -> None:
        """It holds the whole demand, images included."""
        old, self.delivery = self.delivery, None
        if old is not None:
            old.cancel()
            old.deleteLater()

    def _attach_delivery(self) -> None:
        self._generation += 1
        self._drop_delivery()
        self.delivery = AssistedDelivery(self.session, self._clipboard, self._context.open_app, self)
        self.delivery.answered.connect(self._on_answered)
        self.delivery.failed.connect(self._on_failed)
        self.delivery.catcher.ignored.connect(self._on_ignored)

    # ----- the automatic work (1.0) -------------------------------------------------------------
    def _auto_team(self) -> dict[str, str]:
        ai = self._context.ai
        if ai is None:
            return {}
        ready = ai.usable()
        return {pid: name for pid, name in self._context.team().items() if pid in ready}

    def _by_hand_team(self) -> dict[str, str]:
        """The IAs that take part only through their apps (Muse), when the others work by themselves."""
        ai = self._context.ai
        if ai is None:
            return {}
        return {pid: name for pid, name in self._context.team().items() if ai.state(pid)[0] == "assisted"}

    @Slot(str)
    def toggleByHand(self, platform_id: str) -> None:
        self._left_out ^= {platform_id}
        self._rebuild()

    def _pass_on_to(self, package) -> str | None:
        """Who can take a request of an IA that works by hand; "" = nobody has to (one reviewer less)."""
        if package.step_id is not None and self._is_image(package):
            return next((pid for pid in (*self.session.draws, *IMAGE_MAKERS)
                         if pid in self.session.team and pid != package.platform_id), None)
        reviewers = self.session.plan.reviewers if self.session.plan is not None else ()
        busy = reviewers if package.purpose is Purpose.REVIEW else ()
        ready = [pid for pid in self._auto_team() if pid in self.session.team and pid not in busy]
        return ready[0] if ready else "" if package.purpose is Purpose.REVIEW and len(reviewers) > 1 else None

    @Slot()
    def passOn(self) -> None:
        """The user does not want to carry this request: an IA that answers by itself does it."""
        session = self.session
        if session is None or not self._auto or self._current_id is None or self._request is not None:
            return
        package = session.package(self._current_id)
        other = self._pass_on_to(package)
        if not self._by_user(package) or other is None:
            return
        self.delivery.cancel()
        name = session.team[package.platform_id]
        if other:
            session.substitute(package.package_id, other)
            self._notice = f"{session.team[other]} ficou com a parte de {name}."
        else:
            session.drop_reviewer(package.platform_id)
            self._notice = f"{name} saiu da discussão."
        self._error = ""
        self._advance()
        self._drive()
        self._rebuild()

    @Slot()
    def skipImage(self) -> None:
        """Go on without the image."""
        if self.session is None or self._current_id is None or not self._state.get("canSkipImage"):
            return
        self.delivery.cancel()
        self.session.skip_image(self._current_id)
        self._error, self._notice = "", "Seguimos sem a imagem."
        self._advance()
        self._drive()
        self._rebuild()

    def _pause(self, reason: str) -> None:
        self._paused = reason

    def _drive(self) -> None:
        """Go on without the user while nothing needs them. Stops for: files to confirm, sensitive
        data, a file that cannot be read, or no IA left to answer."""
        session = self.session
        if session is None or not self._auto or self._paused or self._request is not None:
            return
        if session.phase is Phase.PLAN_REVIEW:
            if any(session.pending_confirmation(step.step_id) for step in session.plan.steps):
                self._notice = "O CEO indicou arquivos de áreas \"Com confirmação\". Escolha quais podem ir."
                return
            session.start_execution()
            self._advance()
        if session.phase in FINISHED_PHASES or self._current_id is None or self._waiting:
            return
        package = session.package(self._current_id)
        if self._is_image(package) and self._by_user(package):
            self._notice = (f"Sua vez: a imagem é gerada no app do {session.team[package.platform_id]}. Leve o pedido e, quando "
                            "ela ficar pronta, baixe: eu pego sozinho na pasta Downloads. Copiar imagem também serve.")
            return
        if self._by_user(package):
            self._notice = f"Sua vez: {session.team[package.platform_id]} participa pelo app. Leve o pedido e traga a resposta."
            return
        if package.findings and not package.approved:
            self._notice = "O pedido tem dados sensíveis. Confira antes de ele sair do PC."
            return
        if not self._goes_alone(package):
            self._notice = f"O pedido leva uma imagem, então vai pelo app: {session.team[package.platform_id]}."
            return
        self._ask()

    def _ask(self) -> None:
        """Send the current request to its IA. Approval is the user's: given when starting an automatic
        demand (free files, no sensitive data) or in the screen, for anything else."""
        session = self.session
        package = session.package(self._current_id)
        if not package.approved:
            session.approve(package.package_id)
        text = session.release(package.package_id)
        ai, self._drawn, self._used = self._context.ai, None, None
        if self._is_image(package):
            request = ai.draw(package.platform_id, text)
        else:
            request = ai.ask(package.platform_id, text, live=True, images=tuple(
                (f"imagem-{key}.png", copied_image.for_eyes(session.image(key))) for key in package.images))
        if request is None:
            self._answered_by_ia(package.package_id, "", "O programa não foi encontrado.")
            return
        self._request = request
        self._began, self._written = time.monotonic(), ""
        request.piece.connect(self._on_piece)
        request.drawn.connect(self._on_drawn)
        request.used.connect(self._on_used)
        self._clock.start()
        self.progressChanged.emit()
        request.done.connect(lambda answer, problem: self._request_done(request, package.package_id, answer, problem))

    def _on_used(self, *numbers: int) -> None:
        self._used = numbers

    def _on_drawn(self, png: bytes) -> None:
        self._drawn = bytes(png)

    def _request_done(self, request, package_id: str, answer: str, problem: str) -> None:
        if request is not self._request:
            return
        self._request = None
        self._clock.stop()
        package = self.session.package(package_id)
        tempos.info("demanda: %s de %s em %.0f s%s", package.purpose.value, package.platform_id,
                    time.monotonic() - self._began, " (falhou)" if problem else "")
        self._spend(package.purpose.value, package.platform_id, len(package.text), self._used, bool(problem), package)
        self._answered_by_ia(package_id, answer, problem)
        self._rebuild()

    def _answered_by_ia(self, package_id: str, answer: str, problem: str) -> None:
        session = self.session
        package = session.package(package_id)
        name = session.team[package.platform_id]
        key = (package.purpose, package.step_id, package.round_number, package.platform_id)
        if self._is_image(package):
            png, self._drawn = self._drawn, None
            if png is None or problem:
                self._no_image.add(package.platform_id)
                self._equip()
                self._notice = f"{name} não conseguiu gerar a imagem ({problem or 'nada veio'})."
                if session.draws:           # another one that also makes images
                    session.substitute(package_id, session.draws[0])
                    self._notice += f" {session.team[session.draws[0]]} assumiu."
                    self._advance()
                    self._drive()
                    return
                # The user still can: the same request, now for the app.
                before = self._notice
                self._drive()
                self._notice = f"{before} {self._notice}" if self._notice != before else before
                return
            captured = CapturedAnswer(package_id, "", png)
            self._on_answered_auto(captured, submit_answer(session, captured), key, name)
            return
        if not problem:
            captured = CapturedAnswer(package_id, answer)
            try:
                result = submit_answer(session, captured)
            except (ValueError, RuntimeError) as error:
                problem = str(error)
            else:
                self._on_answered_auto(captured, result, key, name)
                return
        self._tries[key] = self._tries.get(key, 0) + 1
        if self._tries[key] < TRIES_PER_IA and self._context.ai.available(package.platform_id):
            self._notice = f"{name} não respondeu ({problem}). Tentando de novo."
            self._ask()
            return
        self._replace_ia(package, name, problem)

    def _on_answered_auto(self, captured, result, key, name: str) -> None:
        """An answer arrived; an unreadable plan or vote counts as a failed try of that IA."""
        session = self.session
        self._error = ""
        self._notice = f"Resposta de {name} recebida."
        purpose = key[0]
        unreadable = ((purpose is Purpose.PLAN and not result.ok)
                      or (purpose is Purpose.REVIEW and result.verdict is Verdict.INDETERMINATE))
        if unreadable:
            self._tries[key] = self._tries.get(key, 0) + 1
            self._notice = f"{name} respondeu fora do formato. Pedindo de novo."
            if session.spent:
                session.spent[-1] = replace(session.spent[-1], failed=True)
        if purpose is Purpose.PLAN and not result.ok:
            # Each turn is a new conversation: the short correction would make no sense alone.
            self._current_id = session.request_plan(fresh=True).package_id
        else:
            self._advance()
        if unreadable and self._tries[key] >= TRIES_PER_IA:
            self._replace_ia(session.package(self._current_id), name, "respostas fora do formato combinado")
            return
        self._drive()

    def _replace_ia(self, package, name: str, problem: str) -> None:
        session = self.session
        busy = set(session.plan.reviewers) if package.purpose is Purpose.REVIEW else set()
        tried = {key[3] for key, count in self._tries.items()
                 if key[:3] == (package.purpose, package.step_id, package.round_number) and count >= TRIES_PER_IA}
        ready = [pid for pid in self._auto_team() if pid in session.team
                 and pid != package.platform_id and pid not in busy and pid not in tried]
        if ready:
            session.substitute(package.package_id, ready[0])
            self._notice = f"{name} não conseguiu responder ({problem}). {session.team[ready[0]]} assumiu."
        elif package.purpose is Purpose.REVIEW and len(session.plan.reviewers) > 1:
            session.drop_reviewer(package.platform_id)
            self._notice = f"{name} não conseguiu responder ({problem}) e saiu da discussão."
        else:
            self._pause(f"{name} não conseguiu responder: {problem}")
            self._notice = ""
            return
        self._advance()
        self._drive()

    def _stop_request(self) -> None:
        request, self._request = self._request, None
        self._clock.stop()
        if request is not None:
            request.cancel()

    @Slot()
    def pauseAutomatic(self) -> None:
        if self.session is not None and self._auto:
            self._stop_request()
            self._pause("Você pausou a execução.")
            self._notice = ""
            self._rebuild()

    @Slot()
    def resumeAutomatic(self) -> None:
        """Go on (after a pause, an error, or reopening the app). Failed IAs get new tries."""
        if self.session is None or self.session.phase in FINISHED_PHASES or self._request is not None:
            return
        ai = self._context.ai
        if ai is not None:
            ai.refresh()
        if not self._auto_team():
            self._error = "Nenhuma IA de linha de comando está pronta neste PC."
            self._rebuild()
            return
        if self.delivery is not None:
            self.delivery.cancel()
        self._withdraw_extension()
        self._auto, self._paused, self._tries, self._waiting = True, "", {}, False
        self._no_image = set()
        self.session.shows_images = False
        self.session.welcome(self._auto_team())      # an IA that was failing when it began may be back
        self._equip()
        self._error = self._notice = ""
        if self._current_id is not None:
            package = self.session.package(self._current_id)
            if package.images and not self._by_user(package) and not self._goes_alone(package):
                self.session.prepare_again(package.package_id)       # written for an app, with images to paste
                self._advance()
        if self._current_id is None and self._blocked_file is None:
            self._advance()
        self._drive()
        self._rebuild()

    @Slot()
    def continueAssisted(self) -> None:
        """Take the rest of this demand to the official apps, by copy and paste."""
        if self.session is None:
            return
        self._stop_request()
        self._auto, self._paused = False, ""
        self.session.shows_images = True
        self._notice = "A partir daqui, você leva os pedidos aos apps."
        self._rebuild()

    # ----- attachments --------------------------------------------------------------------------
    @Slot()
    def attachFiles(self) -> None:
        self._error = ""
        for path in self._context.choose_files():
            try:
                item = read_attachment(path)
            except (AttachmentError, OSError) as error:
                self._error = str(error)
                continue
            self._attachments = [a for a in self._attachments if a[0] != item[0]] + [item]
        self._rebuild()

    @Slot(str)
    def removeAttachment(self, name: str) -> None:
        self._attachments = [item for item in self._attachments if item[0] != name]
        self._rebuild()

    # ----- history --------------------------------------------------------------------------------
    def _store(self) -> None:
        """Keep the demand on disk as it changes. A failure is shown once and never stops the work."""
        store, session = self._context.store, self.session
        if store is None or session is None or not self._demand_id:
            return
        # Only real changes: looking at a demand must not move it in the history.
        mark = (self._demand_id, self._auto, self._saved_note, session_to_dict(session))
        if mark == self._stored:
            return
        now = self._context.clock()
        finished = session.phase in FINISHED_PHASES
        if finished and not self._finished_at:
            self._finished_at = now.isoformat(timespec="seconds")
        try:
            store.save(self._demand_id, session, self._created, now, PHASE_LABELS[session.phase], self._auto,
                       self._finished_at if finished else "", self._saved_note)
            self._history, self._stored = None, mark
        except (OSError, HistoryError):
            log.exception("Não foi possível salvar a demanda")
            self._state["error"] = self._state["error"] or "Não foi possível salvar esta demanda no PC."

    def _history_items(self) -> list[dict]:
        if self._context.store is None:
            return []
        if self._history is None:
            items = []
            for record in self._context.store.list():
                try:
                    when = datetime.fromisoformat(record.finished or record.updated)
                except ValueError:
                    continue
                items.append({"id": record.demand_id, "title": record.title, "status": record.status,
                              "finished": bool(record.finished), "ias": ", ".join(record.ias),
                              "date": f"{when:%d/%m/%Y %H:%M}", "saved": record.saved_note})
            self._history = items
        return self._history

    @Slot(str)
    def openDemand(self, demand_id: str) -> None:
        """A demand from the history: the result when finished, or where it stopped (paused)."""
        store, memory = self._context.store, self._context.memory()
        if store is None:
            return
        try:
            record = store.record(demand_id)
            session = store.load(demand_id, memory.read)
        except HistoryError as error:
            self._error = str(error)
            self._rebuild()
            return
        self.reset()
        self.session, self.index = session, session.index
        session.lessons = self._context.lessons
        self._demand_id, self._created = demand_id, record.created
        self._finished_at, self._saved_note = record.finished, record.saved_note
        self._auto = record.automatic
        session.shows_images = not record.automatic
        if record.automatic:
            self._equip()
        self._attach_delivery()
        self._stored = (demand_id, self._auto, self._saved_note, session_to_dict(session))
        if session.phase not in FINISHED_PHASES:
            self._advance()
            if self._auto:
                self._pause("Demanda reaberta. Continue quando quiser.")
        self._rebuild()

    @Slot(str)
    def removeDemand(self, demand_id: str) -> None:
        if self._context.store is None:
            return
        try:
            self._context.store.remove(demand_id)
            self._notice, self._error = "Demanda tirada do histórico.", ""
        except (HistoryError, OSError):
            self._error = "Não foi possível tirar a demanda do histórico."
        self._history = None
        self._rebuild()

    # ----- the result goes on -----------------------------------------------------------------------
    @Slot()
    def keepFinal(self) -> None:
        """"Salvar no cérebro": one click; the place is chosen automatically and can be undone."""
        if self.session is None or self.session.phase not in FINISHED_PHASES or self._context.keep is None:
            return
        author = " e ".join(dict.fromkeys(self.session.team[s.platform_id] for s in self.session.plan.steps))
        text, title = self.session.final().artifact, note_title(self.session)
        if text.lstrip()[:15].lower().startswith(("<!doctype", "<html")):
            text = f"```html\n{text.strip()}\n```"       # a page is shown as code, not mixed with the document
        if not text.lstrip().startswith("# "):
            text = f"# {title}\n\n{text}"
        self._context.keep(text, f"demanda feita por {author}")

    @property
    def has_page(self) -> bool:
        return self._page() is not None

    @property
    def demand_id(self) -> str:
        return self._demand_id

    @property
    def finished(self) -> bool:
        return self.session is not None and self.session.phase in FINISHED_PHASES

    def images(self) -> dict[str, bytes]:
        return {key: self.session.image(key) for key in self.session.image_ids()}

    def _page(self) -> tuple[str, dict, dict] | None:
        """(title, files, images) of the delivery, or of the version being discussed."""
        session = self.session
        files = find_site(session.artifact) if session is not None and session.artifact is not None else None
        if files is None:
            return None
        return site_title(files) or note_title(session), files, self.images()

    def delivery_project(self) -> tuple[str, str, str, dict | None, dict] | None:
        """(title, demand, text, files of a site or None, images) of a finished demand."""
        if not self.finished:
            return None
        text = self.session.final().artifact
        files = find_site(text)
        return (files and site_title(files)) or note_title(self.session), self.session.demand, text, files, self.images()

    def let_continue(self, to_terminal: Callable[..., str]) -> None:
        self._context = replace(self._context, to_terminal=to_terminal)
        self._rebuild()

    @Slot()
    def continueInTerminal(self) -> None:
        project = self.delivery_project()
        if project is not None and self._context.to_terminal is not None:
            self._notice = self._context.to_terminal(*project)
            self._rebuild()

    @Slot()
    def runPage(self) -> None:
        page = self._page()
        if page is not None and self._context.run_page is not None:
            self._error = self._context.run_page(*page)
            self._rebuild()

    @Slot()
    def savePage(self) -> None:
        page = self._page()
        if page is not None and self._context.save_page is not None:
            self._notice = self._context.save_page(*page)
            self._rebuild()

    # ----- Claude Desktop extension (0.7) -----------------------------------------------------
    def _uses_extension(self, platform_id: str) -> bool:
        outbox = self._context.outbox
        return (outbox is not None and platform_id == outbox.platform_id
                and self._context.claude_delivery() == "extension")

    def _withdraw_extension(self) -> None:
        if self._via_extension and self._context.outbox is not None:
            self._context.outbox.withdraw()
        self._via_extension = False
        self._extension_taken = False

    def _release_to_extension(self, package_id: str) -> str:
        """The package is approved; offer it to the extension (only this one, nothing else)."""
        session = self.session
        package = session.package(package_id)
        text = session.release(package_id)  # refuses anything not approved
        title = self._package_item(package)["title"]
        images = tuple((self._image_label(step_id), session.image(step_id)) for step_id in package.images)
        ia_name = session.team.get(package.platform_id, package.platform_id)
        self._context.outbox.offer(OutboxItem(package_id, package.platform_id, ia_name, title, text, images))
        self._via_extension = True
        self._extension_taken = False
        opened, message = self._context.open_app(package.platform_id)
        lines = [f"Pedido liberado para o {ia_name}. No Claude Desktop, peça: pegue o pedido do Pluribus. "
                 "A resposta volta sozinha para cá."]
        if not opened:
            lines.append(f"{message} Abra o Claude Desktop manualmente.")
        return " ".join(lines)

    def canvas_graph(self) -> dict | None:
        """The current demand as blocks and arrows (0.8), or None when there is no demand."""
        if self.session is None:
            return None
        from pluribus.orchestration.canvas import build_canvas
        taken = (self._current_id,) if (self._waiting and self._via_extension and self._extension_taken) else ()
        return build_canvas(self.session, taken).to_dict()

    def _on_extension_taken(self, item: OutboxItem) -> None:
        if self._via_extension and item.package_id == self._current_id:
            self._extension_taken = True
            self._notice = f"O {item.ia_name} pegou o pedido pela extensão."
            self._rebuild()

    def _on_extension_answer(self, item: OutboxItem, text: str) -> None:
        """Called by the bridge (Qt thread). Raising OutboxError keeps the request open for the IA."""
        if self.session is None or not self._via_extension or item.package_id != self._current_id:
            raise OutboxError("Este pedido não está mais aberto no Pluribus.")
        answer = CapturedAnswer(item.package_id, text)
        try:
            result = submit_answer(self.session, answer)
        except (ValueError, RuntimeError) as error:
            self._error = str(error)
            self._rebuild()
            raise OutboxError(str(error)) from None
        self._via_extension = False  # already cleared in the outbox
        self._extension_taken = False
        self._on_answered(answer, result)

    @Slot()
    def useAssistedInstead(self) -> None:
        """Plan B: the extension did not work; the same approved request goes by copy and paste."""
        if self.session is None or self._current_id is None or not self._waiting or not self._via_extension:
            return
        self._withdraw_extension()
        package = self.session.package(self._current_id)
        copy_protected(self._clipboard, package.text)
        kind = self.delivery.arm(package)
        self._instruction = instruction(package, self.session.team.get(package.platform_id, package.platform_id),
                                        kind)
        self._error = ""
        self._notice = "O pedido saiu da extensão e foi copiado para a entrega assistida."
        self._rebuild()

    @Slot(bool)
    def approveAndSend(self, acknowledge_sensitive: bool) -> None:
        if self.session is None or self._current_id is None or self._waiting or self._request is not None:
            return
        self._error = ""
        self._notice = ""
        try:
            package = self.session.approve(self._current_id, acknowledge_sensitive=acknowledge_sensitive)
            if self._auto and self._context.ai is not None and self._context.ai.available(package.platform_id) \
                    and self._goes_alone(package):
                self._paused = ""
                self._ask()
                self._rebuild()
                return
            if self._uses_extension(package.platform_id) and not self._context.extension_ready():
                self._notice = ("A ponte com o Claude Desktop não está aberta; "
                                "o pedido foi para a entrega assistida.")
            if self._uses_extension(package.platform_id) and self._context.extension_ready():
                self._instruction = self._release_to_extension(self._current_id)
            else:
                self._instruction = self.delivery.deliver(self._current_id)
            self._waiting = True
        except SensitiveDataNotAcknowledged as error:
            self._error = str(error)
        except (SessionError, ValueError) as error:
            self._error = str(error)
        self._rebuild()

    @Slot()
    def copyAgain(self) -> None:
        """While waiting, put the same approved package back on the clipboard (no new release)."""
        if self.session is None or self._current_id is None or not self._waiting or self._via_extension:
            return
        package = self.session.package(self._current_id)
        self.delivery.catcher.cancel()
        copy_protected(self._clipboard, package.text)
        self.delivery.arm(package)
        self._notice = "Pedido copiado de novo."
        self._rebuild()

    @Slot(str)
    def copyAttachedImage(self, step_id: str) -> None:
        """While waiting, copy an image that goes with the request; the answer catcher ignores it."""
        if self.session is None or self._current_id is None or not self._waiting:
            return
        if self.delivery.copy_attached_image(self._current_id, step_id):
            self._notice = (f"Imagem da etapa {self._step_number(step_id)} copiada. "
                            "Cole na mesma mensagem, antes de enviar.")
        self._rebuild()

    @Slot(str)
    def submitManual(self, text: str) -> None:
        """Fallback when the automatic capture did not happen: the user pastes the answer here."""
        if self.session is None or self._current_id is None or not self._waiting or not text.strip():
            return
        self.delivery.catcher.cancel()
        try:
            result = submit_answer(self.session, CapturedAnswer(self._current_id, text))
        except (ValueError, RuntimeError) as error:
            self._error = str(error)
            self._rebuild()
            return
        self._on_answered(CapturedAnswer(self._current_id, text), result)

    @Slot()
    def requestFreshPlan(self) -> None:
        if self.session is None or self.session.phase is not Phase.PLANNING:
            return
        if self.delivery is not None:
            self.delivery.cancel()
        self._stop_request()        # an IA may still be answering the plan that is being replaced
        self._withdraw_extension()
        self._current_id = self.session.request_plan(fresh=True).package_id
        self._waiting = False
        self._instruction = ""
        self._notice = "Pedido completo preparado, para uma conversa nova com o CEO."
        self._drive()
        self._rebuild()

    @Slot(str, str)
    def confirmFile(self, step_id: str, path: str) -> None:
        self._plan_action(lambda: self.session.confirm_file(step_id, path))

    @Slot(str, str)
    def removeFile(self, step_id: str, path: str) -> None:
        self._plan_action(lambda: self.session.remove_file(step_id, path))

    def _plan_action(self, action) -> None:
        if self.session is None:
            return
        try:
            action()
            self._error = ""
        except (SessionError, PermissionError) as error:
            self._error = str(error)
        self._rebuild()

    @Slot()
    def startExecution(self) -> None:
        if self.session is None:
            return
        try:
            self.session.start_execution()
            self._error = ""
            self._notice = "Plano aprovado. Vamos à primeira etapa."
            self._advance()
            self._drive()
        except SessionError as error:
            self._error = str(error)
        self._rebuild()

    @Slot()
    def removeBlockedFile(self) -> None:
        if self.session is None or self._blocked_file is None:
            return
        step_id, path = self._blocked_file
        try:
            self.session.remove_file_from_step(step_id, path)
            self._error = ""
            self._notice = f"'{path}' foi retirado da etapa."
        except SessionError as error:
            self._error = str(error)
        self._blocked_file = None
        self._advance()
        self._drive()
        self._rebuild()

    @Slot()
    def copyFinal(self) -> None:
        if self.session is None or self.session.phase not in FINISHED_PHASES:
            return
        copy_protected(self._clipboard, self.session.final().artifact)
        self._notice = "Entrega copiada."
        self._rebuild()

    @Slot(int)
    def copyImage(self, number: int) -> None:
        if self.session is None or self.session.phase not in FINISHED_PHASES:
            return
        images = self.session.final().images
        if 0 <= number < len(images) and copy_protected_png(self._clipboard, images[number][1]):
            self._notice = f"Imagem {number + 1} copiada."
        self._rebuild()

    @Slot()
    def closeDiscussion(self) -> None:
        """The user approves the version under discussion and ends the demand."""
        if self.session is None or self.session.phase not in (Phase.DISCUSSION, Phase.REVISION):
            return
        if self.delivery is not None:
            self.delivery.cancel()  # a late answer from an IA is no longer read
        self._stop_request()
        self._paused = ""
        self._withdraw_extension()
        self.session.close_by_user()
        self._current_id = None
        self._waiting = False
        self._instruction = ""
        self._error = ""
        self._notice = "Você aprovou esta versão. A discussão foi encerrada."
        self._rebuild()

    @Slot()
    def addCopiedImage(self) -> None:
        """Add the image the user copied to the delivery (version under discussion or final)."""
        session = self.session
        if session is None or session.phase not in (Phase.DISCUSSION, Phase.REVISION, *FINISHED_PHASES):
            return
        self._add_image(self._copied_image())

    def _add_image(self, png: bytes | None) -> None:
        session = self.session
        if png is None:
            return
        try:
            session.attach_image(png)
        except (SessionError, ValueError) as error:
            self._error = str(error)
            self._rebuild()
            return
        self._error = ""
        self._generation += 1          # the same address may show another picture
        if session.phase in FINISHED_PHASES:
            self._notice = "Imagem adicionada à entrega."
        else:
            self._notice = "Imagem adicionada. Ela vai junto nos próximos pedidos do time."
            if not self._waiting:
                self._advance()  # the request on screen is prepared again with the image
        self._rebuild()

    def _copied_image(self) -> bytes | None:
        """The image the user copied from an IA (never one Pluribus copied itself)."""
        mime = self._clipboard.mimeData()
        own = mime is None or mime.hasFormat(OWN_FORMAT)
        png = None if own else copied_image.read(mime)
        source = "" if own or png is not None else copied_image.address(mime)
        if source:
            png = copied_image.fetch(source)
        if png is None:
            if not own:
                copied_image.note_formats(mime)
            self._error = ("A cópia não chegou aqui: o que está copiado ainda é o que o Pluribus copiou. " if own else
                           "O app copiou só o endereço da imagem, e ela não pôde ser buscada. " if source else
                           "O que está copiado não é uma imagem. ") + \
                ("Baixe a imagem no app da IA: o Pluribus pega sozinho na pasta Downloads." if self._watch.armed else
                 "Baixe a imagem no app da IA e escolha o arquivo aqui.")
            self._rebuild()
        return png

    @Slot()
    def chooseImage(self) -> None:
        """The image as a file, for when copying does not work: it comes whole, in its own proportions."""
        path = self._context.choose_image()
        if path:
            self.takeImageFile(path)

    @Slot(str)
    def takeImageFile(self, path: str) -> None:
        """A file chosen or dropped by the user: for the step that waits, or for the delivery."""
        session = self.session
        if session is None:
            return
        if path.startswith("file:"):
            path = QUrl(path).toLocalFile()
        waiting = self._waiting and self._current_id is not None \
            and session.package(self._current_id).purpose is Purpose.STEP
        if not waiting and session.phase not in (Phase.DISCUSSION, Phase.REVISION, *FINISHED_PHASES):
            return
        png = copied_image.from_file(path)
        if png is None:
            self._error = "Este arquivo não é uma imagem que o Pluribus consiga ler."
            self._rebuild()
        elif waiting:
            self._use_image(png)
        else:
            self._add_image(png)

    @Slot()
    def useCopiedImage(self) -> None:
        """While a step waits: take the image the user has just copied (when the automatic capture missed it)."""
        if self.session is None or self._current_id is None or not self._waiting:
            return
        package = self.session.package(self._current_id)
        if package.purpose is not Purpose.STEP:
            return
        self._use_image(self._copied_image())

    def _use_image(self, png: bytes | None) -> None:
        if png is None:
            return
        self.delivery.catcher.cancel()
        answer = CapturedAnswer(self._current_id, "", png)
        try:
            result = submit_answer(self.session, answer)
        except (ValueError, RuntimeError) as error:
            self._error = str(error)
            self._rebuild()
            return
        self._on_answered(answer, result)

    def _on_download(self, path: str) -> None:
        """A new image in Downloads while a step waits for one."""
        if not self._watch.armed:
            return
        if made_by_an_ia(Path(path)):
            self._take_download(path)
        else:
            self._downloaded = path
            self._rebuild()

    @Slot()
    def useDownloaded(self) -> None:
        if self._downloaded and self._waiting:
            self._take_download(self._downloaded)

    def _take_download(self, path: str) -> None:
        png = copied_image.from_file(path)
        if png is None:
            return
        self._use_image(png)
        if not self._error:
            self._notice = f"Usei a imagem que você baixou: {Path(path).name}."
            self._rebuild()

    # ----- after the delivery (1.0): edit, go back to the team, change the image ---------------
    def _still_open(self) -> list[dict]:
        """Without consensus: what each one still wanted, so the user can decide."""
        session = self.session
        if session.phase is not Phase.NO_CONSENSUS:
            return []
        return [{"ia": session.team[pid], "text": " ".join((*vote.critiques, *vote.suggestions))[:400] or "Pediu ajustes."}
                for pid, vote in session.votes().items() if vote.verdict is not Verdict.APPROVE]

    def _drawers(self) -> tuple[str, ...]:
        return self._context.ai.drawers() if self._context.ai is not None else ()

    @Slot(result=str)
    def finalText(self) -> str:
        """The delivery exactly as it is, to be edited (the screen breaks very long lines)."""
        return self.session.final().artifact if self.finished else ""

    @Slot(str)
    def editFinal(self, text: str) -> None:
        if not self.finished:
            return
        try:
            self.session.edit(text)
            self._error, self._notice = "", "Sua versão foi salva." if self.session.edited else ""
        except SessionError as error:
            self._error = str(error)
        self._rebuild()

    @Slot(str)
    def reopenDiscussion(self, guidance: str) -> None:
        """Back to the discussion, with what the user wants changed."""
        if not self.finished:
            return
        try:
            self.session.reopen(guidance)
        except SessionError as error:
            self._error = str(error)
            self._rebuild()
            return
        self._stop_advice()
        self._stop_drawing()
        self._error, self._finished_at, self._saved_note, self._note_draft = "", "", "", None
        self._advance()
        if self.session.text_only and self._auto_team():
            self.resumeAutomatic()
        self._notice = self._notice or "De volta ao time."
        self._rebuild()
        self.demandStarted.emit()

    def _image_id(self, number: int) -> str | None:
        ids = self.session.image_ids() if self.finished else ()
        return ids[number] if 0 <= number < len(ids) else None

    def _swap_image(self, image_id: str, png: bytes | None) -> None:
        if png is None:
            return
        try:
            self.session.replace_image(image_id, png)
        except (SessionError, ValueError) as error:
            self._error = str(error)
        else:
            self._generation += 1
            self._error, self._notice = "", "Imagem trocada."
        self._rebuild()

    @Slot(int)
    def swapForCopied(self, number: int) -> None:
        image_id = self._image_id(number)
        if image_id is not None:
            self._swap_image(image_id, self._copied_image())

    @Slot(int)
    def swapForFile(self, number: int) -> None:
        image_id = self._image_id(number)
        path = self._context.choose_image() if image_id is not None else ""
        if path:
            png = copied_image.from_file(path)
            self._error = "" if png is not None else "Este arquivo não é uma imagem que o Pluribus consiga ler."
            self._swap_image(image_id, png) if png is not None else self._rebuild()

    @Slot(int)
    def dropImage(self, number: int) -> None:
        image_id = self._image_id(number)
        if image_id is not None:
            self.session.drop_image(image_id)
            self._error, self._notice = "", "Imagem tirada da entrega."
            self._rebuild()

    @Slot(str, str)
    def redrawImage(self, platform_id: str, guidance: str) -> None:
        """Make the image of the delivery again (or a first one), with what the user wants different."""
        if not self.finished or self._drawing_again is not None or platform_id not in self._drawers():
            return
        session, guidance = self.session, guidance.strip()
        image_id = self._image_id(0) or ""
        about = session.plan.step(image_id).task if image_id and not is_extra_image(image_id) else session.demand
        text = f"Gere a imagem descrita entre <<< e >>>.\n<<<\n{about}\n>>>"
        if guidance:
            text += f"\n\nO usuário viu uma versão e pediu esta mudança, que vale mais que a descrição:\n<<<\n{guidance}\n>>>"
        if find_sensitive(guidance) and self._warned_image != guidance:
            self._warned_image = guidance
            self._error = "O pedido parece ter dados sensíveis. Clique de novo para enviar assim mesmo."
            self._rebuild()
            return
        request, got, used = self._context.ai.draw(platform_id, text), [], []
        if request is None:
            return
        name = self._context.team().get(platform_id, platform_id)
        self._drawing_again = request
        self._error, self._notice = "", f"{name} está gerando a imagem. Leva 1 ou 2 minutos."
        request.drawn.connect(lambda png: got.append(bytes(png)))
        request.used.connect(lambda *numbers: used.append(numbers))
        request.done.connect(lambda _answer, problem: self._redrawn(
            request, name, image_id, got[-1] if got else None, problem, platform_id, len(text), used))
        self._rebuild()

    def _redrawn(self, request, name: str, image_id: str, png: bytes | None, problem: str, platform_id: str,
                 sent: int, used: list) -> None:
        if request is not self._drawing_again:
            return
        self._drawing_again, self._notice = None, ""
        read, cached, written = used[-1] if used else (None, 0, 0)
        if png is not None or used:
            self.session.spent.append(Spent("", REDRAW, platform_id, None, self.session.round_number, read, cached, written, sent,
                                            True, png is None))
        if png is None or problem:
            self._error = f"{name} não conseguiu gerar a imagem ({problem or 'nada veio'}). A anterior continua."
            self._rebuild()
        elif image_id and image_id in self.session.image_ids():
            self._swap_image(image_id, png)
        else:
            self._add_image(png)

    def _stop_drawing(self) -> None:
        request, self._drawing_again = self._drawing_again, None
        if request is not None:
            request.cancel()

    # ----- the note for the memory (written only with the user's approval) -------------------
    @Slot()
    def prepareNote(self) -> None:
        if self.session is None or self.session.phase not in FINISHED_PHASES or self._saved_note:
            return
        self._note_when = self._context.clock()
        self._note_draft = for_screen(compose_note(self.session, self._note_when))
        self._error = ""
        self._notice = "Confira e edite a nota. Ela só é gravada quando você clicar em guardar."
        self._rebuild()

    @Slot()
    def cancelNote(self) -> None:
        self._note_draft = None
        self._notice = "Nada foi gravado."
        self._error = ""
        self._rebuild()

    @Slot(str, bool)
    def saveNote(self, text: str, acknowledge_sensitive: bool) -> None:
        if not self.finished or self._note_draft is None:
            return
        self._note_draft = text  # keep the user's edits, whatever happens
        try:
            saved = save_note(self._context.memory(), note_title(self.session), text, self._note_when,
                              acknowledge_sensitive, [png for _, png in self.session.final().images])
        except SensitiveNoteNotAcknowledged as error:
            self._error = str(error)
        except NoteRefused as error:
            self._error = str(error)
        else:
            self._saved_note = saved.relative_path
            self._note_draft = None
            self._error = ""
            extra = f" com {len(saved.images)} imagem(ns) ao lado" if saved.images else ""
            self._notice = (f"Nota guardada em {saved.relative_path}{extra}. "
                            "Ela fica na Inbox para a sua revisão.")
        self._rebuild()

    @Slot()
    def reset(self) -> None:
        self._stop_request()
        self._stop_advice()
        self._stop_drawing()
        self._auto, self._paused, self._tries = False, "", {}
        self._no_image = set()
        self._demand_id = self._created = self._finished_at = ""
        self._attachments = []
        self._note_draft = None
        self._note_when = None
        self._saved_note = ""
        self._drop_delivery()
        self._withdraw_extension()
        self.session = None
        self.index = None
        self._current_id = None
        self._waiting = False
        self._instruction = ""
        self._error = ""
        self._notice = ""
        self._blocked_file = None
        self._rebuild()

    @property
    def working(self) -> bool:
        """An IA is answering right now (the window asks before closing)."""
        return self._request is not None

    def close(self) -> None:
        """The app is closing: stop the IA; the demand stays in the history, to continue later."""
        self._stop_request()
        self._stop_advice()
        self._stop_drawing()

    @Slot()
    def refresh(self) -> None:
        self._rebuild()


def flow_qml_url():
    from PySide6.QtCore import QUrl
    from pluribus.desktop.home import QML_DIR
    return QUrl.fromLocalFile(str(QML_DIR / "FlowMain.qml"))


class FlowImageProvider(QQuickImageProvider):
    """Serves the session's images to QML as image://pluribus/<generation>/<step_id>.
    Images stay in memory only; nothing is written to disk."""

    def __init__(self, bridge: FlowBridge) -> None:
        super().__init__(QQuickImageProvider.ImageType.Image)
        self._bridge = bridge

    def requestImage(self, image_id, size, requested_size):  # noqa: N802 (Qt API)
        png = self._bridge.image_bytes(image_id)
        image = QImage.fromData(png, "PNG") if png else QImage()
        if image.isNull():
            return image
        width, height = requested_size.width(), requested_size.height()
        smooth = Qt.TransformationMode.SmoothTransformation
        # QML often asks by width only (height 0): scale by that side, never up.
        if width > 0 and height > 0:
            image = image.scaled(requested_size.boundedTo(image.size()), Qt.AspectRatioMode.KeepAspectRatio, smooth)
        elif 0 < width < image.width():
            image = image.scaledToWidth(width, smooth)
        elif 0 < height < image.height():
            image = image.scaledToHeight(height, smooth)
        return image


def create_flow_widget(bridge: FlowBridge, parent=None):
    from pluribus.desktop.home import create_qml_widget
    widget, errors = create_qml_widget("flow", bridge, flow_qml_url(), parent,
                                       {"pluribus": FlowImageProvider(bridge)})
    if widget is not None:
        widget._bridge = bridge  # keep the bridge alive as long as the screen
    return widget, errors

