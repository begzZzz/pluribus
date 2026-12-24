"""One door to the command-line IAs (1.0): the assistant, demands, documents and the brain use it.

It runs the user's own installed and signed-in programs through the turn process of 0.8:
text in, text out, tools off, API keys removed from the environment. ChatGPT answers
through Codex and Gemini through Agy, with the same account. Muse has one too (Muse Code),
but it is not connected here yet, so Muse takes part only in the assisted mode.

"Available" means the program is installed. "Verified" means it really answered in this
session; the screen never claims a login that was not seen working.
"""

from __future__ import annotations

import logging
import re
import time
from typing import Callable

from PySide6.QtCore import QObject, QTimer, Signal

from pluribus.desktop.conversations import (
    DRAW_NOTES, DRAWERS, LIVE_CLAUDE, QUICK_CLAUDE, RUNNERS, SEES, Runner, TurnProcess, seeing,
)
from pluribus.desktop.terminals import find_cli

log = logging.getLogger(__name__)

RETRY_AFTER = 10 * 60      # seconds: a plan limit or a bad connection passes, and the IA gets a new chance
PLATFORM_COMMANDS = {"claude": "claude", "chatgpt": "codex", "gemini": "agy"}
_RUNNER_BY_COMMAND = {runner.command: runner for runner in RUNNERS}

# What each one is usually strong at. Only orders the IAs that are really available.
STRENGTHS = {
    "code": ("claude", "chatgpt", "gemini"),
    "writing": ("claude", "chatgpt", "gemini"),
    "analysis": ("claude", "gemini", "chatgpt"),
    "general": ("claude", "chatgpt", "gemini"),
}
_KINDS = (
    ("code", re.compile(r"\b(c[oó]digo|python|javascript|programa(r|ção)?|script|bug|sql|html|fun[cç][aã]o|api|"
                        r"classe|compil\w+|regex)\b", re.I)),
    ("writing", re.compile(r"\b(escrev\w+|redij\w+|reda[cç][aã]o|post|texto|e-?mail|carta|resum\w+|legenda|"
                           r"artigo|revis\w+|traduz\w*)\b", re.I)),
    ("analysis", re.compile(r"\b(analis\w+|compar\w+|avali\w+|documento|planilha|relat[oó]rio|risco|dados|"
                            r"diferen[cç]a)\b", re.I)),
)


def task_kind(text: str) -> str:
    return next((kind for kind, pattern in _KINDS if pattern.search(text)), "general")


class AiRequest(QObject):
    """One question in progress. `done` fires once with (answer, problem), unless cancelled."""
    done = Signal(str, str)
    piece = Signal(str)          # the answer as it is written, when the IA can do it
    used = Signal(int, int, int)     # tokens read, of them reused, written: before `done`, when known
    drawn = Signal(bytes)        # the image that was asked for, before `done`

    def __init__(self, platform_id: str, turn, parent=None, plan_b=None) -> None:
        super().__init__(parent)
        self.platform_id = platform_id
        self._plan_b = plan_b    # makes the ordinary turn, if this program is too old for the live one
        self._use(turn)

    def _use(self, turn) -> None:
        self._turn = turn
        turn.done.connect(self._finished)
        if hasattr(turn, "piece"):
            turn.piece.connect(self.piece)
        if hasattr(turn, "used"):
            turn.used.connect(self.used)
        if hasattr(turn, "drawn"):
            turn.drawn.connect(self.drawn)

    def _finished(self, answer: str, problem: str) -> None:
        turn, self._turn = self._turn, None
        if turn is not None and "unknown option" in problem and self._plan_b is not None:
            turn.deleteLater()
            make, self._plan_b = self._plan_b, None
            self._use(make())
            self._turn.start()
            return
        if turn is not None:
            turn.deleteLater()
            self.done.emit(answer.strip(), problem if problem or answer.strip() else "A IA respondeu vazio.")

    def cancel(self) -> None:
        turn, self._turn = self._turn, None
        self._plan_b = None
        if turn is not None:
            turn.stop()
            turn.deleteLater()

    @property
    def running(self) -> bool:
        return self._turn is not None


class AiService(QObject):
    changed = Signal()     # availability or a verification changed

    def __init__(self, which: Callable[[str], str | None] = find_cli, make_turn=TurnProcess, parent=None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        super().__init__(parent)
        self._now, self._failed_at = clock, {}
        self._which, self._make_turn = which, make_turn
        self._programs: dict[str, str] | None = None
        self._checks: dict[str, tuple[str, str]] = {}    # platform -> (state, detail)
        self._requests: set[AiRequest] = set()
        self._old_claude = False      # the installed Claude Code does not know the live options

    # ----- availability ------------------------------------------------------------------------
    def programs(self) -> dict[str, str]:
        """platform -> program path. Looked up once; `refresh` looks again."""
        if self._programs is None:
            found = {}
            for platform_id, command in PLATFORM_COMMANDS.items():
                try:
                    path = self._which(command)
                except OSError:
                    path = None
                if path:
                    found[platform_id] = path
            self._programs = found
        return self._programs

    def refresh(self) -> None:
        """Look for the programs again and give the ones that failed a new chance."""
        self._programs = None
        self._checks = {pid: check for pid, check in self._checks.items() if pid in self.programs() and check[0] != "failed"}
        self.changed.emit()

    def available(self, platform_id: str) -> bool:
        return platform_id in self.programs()

    def usable(self) -> tuple[str, ...]:
        """Available and not failing (a failed one returns after a new check, an answer or some minutes)."""
        return tuple(pid for pid in self.programs() if self._checks.get(pid, ("", ""))[0] != "failed"
                     or self._now() - self._failed_at.get(pid, 0) >= RETRY_AFTER)

    def state(self, platform_id: str) -> tuple[str, str]:
        """(state, detail): missing, installed, checking, verified or failed."""
        if platform_id not in PLATFORM_COMMANDS:
            return "assisted", "Participa copiando e colando; o Muse Code ainda não está ligado ao Pluribus."
        if not self.available(platform_id):
            return "missing", f"O programa '{PLATFORM_COMMANDS[platform_id]}' não foi encontrado neste PC."
        return self._checks.get(platform_id, ("installed", "Instalada; ainda não respondeu nesta sessão."))

    def note(self, platform_id: str) -> str:
        runner = _RUNNER_BY_COMMAND.get(PLATFORM_COMMANDS.get(platform_id, ""))
        return runner.note if runner else ""

    def choose(self, text: str, exclude: tuple[str, ...] = ()) -> str | None:
        """The available IA best placed for this text, or None."""
        ready = self.usable() or tuple(self.programs())
        return next((pid for pid in STRENGTHS[task_kind(text)] if pid in ready and pid not in exclude), None)

    # ----- asking ------------------------------------------------------------------------------
    def sees(self, platform_id: str) -> bool:
        """Can this IA receive images with a request?"""
        return PLATFORM_COMMANDS.get(platform_id) in SEES and self.available(platform_id)

    def drawers(self) -> tuple[str, ...]:
        """The IAs that generate images by themselves on this PC, the usual one first."""
        return tuple(pid for pid, command in PLATFORM_COMMANDS.items() if command in DRAWERS and self.available(pid))

    def drawer(self, asked: str = "") -> str | None:
        """Who makes this image: the IA named in the request, or the usual one."""
        ready = self.drawers()
        return next((pid for pid in ready if pid in asked.casefold()), ready[0] if ready else None)

    def draw(self, platform_id: str, prompt: str) -> AiRequest | None:
        """Ask for an image: `drawn` brings the PNG, and then `done`. A refusal says nothing about the
        IA's text answers, so it does not count as a failure of the IA."""
        program = self.programs().get(platform_id)
        if program is None or platform_id not in self.drawers():
            return None
        command = PLATFORM_COMMANDS[platform_id]
        return self._begin(platform_id, self._make_turn(DRAWERS[command], program, prompt + DRAW_NOTES[command], self),
                           None, judge=False)

    def ask(self, platform_id: str, prompt: str, live: bool = False, quick: bool = False,
            images: tuple[tuple[str, bytes], ...] = ()) -> AiRequest | None:
        """Start a turn; None when the IA is not available. The caller connects to `done`.
        `live`: the text also comes in pieces. `quick`: a faster model, for talking. Only Claude has
        both; the others answer as always."""
        program = self.programs().get(platform_id)
        if program is None:
            return None
        runner: Runner = _RUNNER_BY_COMMAND[PLATFORM_COMMANDS[platform_id]]
        plan_b = None
        if platform_id == "claude" and (live or quick) and not self._old_claude:
            def plan_b():
                self._old_claude = True
                return self._make_turn(_RUNNER_BY_COMMAND["claude"], program, prompt, self)
            runner = QUICK_CLAUDE if quick else LIVE_CLAUDE
        runner = seeing(runner, images)
        return self._begin(platform_id, self._make_turn(runner, program, prompt, self), None if images else plan_b)

    def _begin(self, platform_id: str, turn, plan_b, judge: bool = True) -> AiRequest:
        request = AiRequest(platform_id, turn, self, plan_b)
        self._requests.add(request)
        request.done.connect(lambda answer, problem: self._note_result(request, problem, judge))
        # Started from the event loop, so a program that fails at once is still reported.
        QTimer.singleShot(0, lambda: turn.start() if request.running else None)
        return request

    def _note_result(self, request: AiRequest, problem: str, judge: bool = True) -> None:
        self._requests.discard(request)
        if problem and not judge:
            log.warning("%s: imagem não gerada", request.platform_id)
            request.deleteLater()
            return
        before = self._checks.get(request.platform_id)
        after = ("failed", problem) if problem else ("verified", "Respondeu nesta sessão.")
        if problem:
            self._failed_at[request.platform_id] = self._now()
            log.warning("%s: turno falhou", request.platform_id)
        if before != after:
            self._checks[request.platform_id] = after
            self.changed.emit()
        request.deleteLater()

    def verify(self, platform_id: str) -> None:
        """A tiny real question: the only honest proof that the program is signed in."""
        if self._checks.get(platform_id, ("", ""))[0] == "checking":
            return
        request = self.ask(platform_id, "Responda apenas com a palavra: pronto")
        if request is None:
            self.refresh()
            return
        self._checks[platform_id] = ("checking", "Perguntando…")
        self.changed.emit()

    @property
    def running_count(self) -> int:
        return sum(1 for request in self._requests if request.running)

    def stop_all(self) -> None:
        for request in list(self._requests):
            request.cancel()
        self._requests.clear()
