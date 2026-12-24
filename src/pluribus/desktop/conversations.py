"""Runs the conversations of the canvas (0.8): one official command-line IA at a time.

Each turn runs the IA's own program, installed and signed in by the user, in its
documented non-interactive mode. Pluribus never sees credentials and never types
into a terminal: an automatic Enter there could approve a permission request.

The IAs only exchange text. Every tool we know how to turn off is off (or, in agy,
denied by rules given for that run only), they start
in an empty temporary folder and the text goes by standard input, never in the
command line. API keys are taken out of the environment, so a turn uses the
user's plan and never bills an API account by accident.
"""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

from PySide6.QtCore import Property, QObject, QProcess, QProcessEnvironment, QTemporaryDir, QTimer, Signal, Slot

from pluribus.advanced.conversation import (
    DEFAULT_STEP, MAX_SPEAKERS, MAX_STEP, MIN_STEP, Conversation, ConversationError, Pause, State, check_step,
)
from pluribus.desktop.screen_text import for_screen
from pluribus.desktop.terminals import find_cli, terminal_path
from pluribus.files import windows_program
from pluribus.orchestration.sensitive import find_sensitive

TURN_TIMEOUT_MS = 10 * 60 * 1000       # without printing anything: an IA that is still writing is not cut
TURN_LIMIT_MS = 40 * 60 * 1000         # in any case
MAX_OUTPUT_BYTES = 4 * 1024 * 1024
MAX_RECEIVED_BYTES = 128 * 1024 * 1024     # with the pieces, which repeat a lot of structure around each word


def _json(text: str):
    try:
        return json.loads(text)
    except RecursionError:
        raise ValueError("JSON aninhado demais") from None


API_VARIABLES = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "OPENAI_API_KEY",
                 "OPENAI_BASE_URL", "CODEX_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "CLAUDECODE")
ANSWER_FILE = "resposta.txt"

# An API key the user chose to use instead of the login of the program (billed by use). None by default:
# whatever is in the environment of Windows is still ignored, so nobody pays by accident.
KEY_VARIABLES = {"claude": "ANTHROPIC_API_KEY", "codex": "CODEX_API_KEY"}
_key_of: Callable[[str], str] = lambda _command: ""


def use_keys(key_of: Callable[[str], str]) -> None:
    """Who knows the key of each program, asked at every turn."""
    global _key_of
    _key_of = key_of

_CODEX_OFF = ("shell_tool", "unified_exec", "apps", "plugins", "browser_use", "browser_use_external",
              "in_app_browser", "computer_use", "multi_agent", "image_generation", "hooks", "view_image",
              "memories", "skill_mcp_dependency_install")

# Deny wins over any rule or mode the user keeps for their own use of agy.
_AGY_SETTINGS = json.dumps({"permissions": {"deny": [f"{action}(*)" for action in (
    "command", "read_file", "write_file", "read_url", "execute_url", "download_url", "mcp")], "allow": [], "ask": []}})


@dataclass(frozen=True)
class Runner:
    command: str
    name: str
    arguments: tuple[str, ...]
    note: str = ""
    live: bool = False      # prints events while it answers (stream-json): the text arrives in pieces
    images: tuple[tuple[str, bytes], ...] = ()      # (file name, PNG) that go with the prompt
    draws: bool = False     # the answer is an image

    def input(self, prompt: str) -> bytes:
        if self.command == "claude" and self.images:
            blocks = [{"type": "text", "text": prompt}]
            for name, png in self.images:
                blocks += [{"type": "text", "text": f"{name}:"}, {"type": "image", "source": {
                    "type": "base64", "media_type": "image/png", "data": base64.b64encode(png).decode("ascii")}}]
            return (json.dumps({"type": "user", "message": {"role": "user", "content": blocks}}) + "\n").encode("utf-8")
        if self.command == "agy":     # one JSON line per prompt
            return (json.dumps({"event": "user", "message": {"content": prompt}}) + "\n").encode("utf-8")
        return prompt.encode("utf-8")


RUNNERS = (
    Runner("claude", "Claude", ("-p", "--output-format", "json", "--tools", "", "--strict-mcp-config",
                                "--safe-mode", "--no-session-persistence")),
    Runner("codex", "Codex", ("exec", "--sandbox", "read-only", "--skip-git-repo-check", "--ephemeral",
                              "--ignore-user-config", "--ignore-rules",
                              *(part for feature in _CODEX_OFF for part in ("--disable", feature)),
                              "-c", 'approval_policy="never"', "-c", 'web_search="disabled"',
                              "--color", "never", "--json", "-o", ANSWER_FILE, "-")),
    Runner("agy", "Agy", ("--input-format", "stream-json", "--output-format", "stream-json", "--sandbox",
                          "--disable-slash-commands", "--settings", _AGY_SETTINGS),
           note="No plano pessoal, o agy pode usar suas conversas para treinar modelos; dá para desligar nas "
                "configurações dele."),
)


# The assistant (1.0): the same Claude, printing the answer as it is written. "Quick" is for
# talking: a fast model that thinks little, because silence is worse than a less deep answer.
_CLAUDE = next(runner for runner in RUNNERS if runner.command == "claude")
_LIVE = ("-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages", *_CLAUDE.arguments[3:])
LIVE_CLAUDE = Runner("claude", "Claude", _LIVE, live=True)
QUICK_CLAUDE = Runner("claude", "Claude", (*_LIVE, "--model", "sonnet", "--effort", "low"), live=True)


# Codex has an image generator of its own, used with the same ChatGPT account. It saves the picture
# itself in its folder, under the id of the conversation, which the --json events tell.
_CODEX = next(runner for runner in RUNNERS if runner.command == "codex")
_at = _CODEX.arguments.index("image_generation")
CODEX_DRAW = Runner("codex", "Codex", (*_CODEX.arguments[:_at - 1], *_CODEX.arguments[_at + 1:]), draws=True)
# Agy delegates to a painter of its own (Nano Banana), used with the same Google account. It saves the
# picture in its folder, under the id of the conversation. Commands, the internet and other tools stay denied;
# files outside its folder would need a permission that nobody is there to give.
_AGY = next(runner for runner in RUNNERS if runner.command == "agy")
_AGY_DRAW_SETTINGS = json.dumps({"permissions": {"deny": [f"{action}(*)" for action in (
    "command", "read_url", "execute_url", "download_url", "mcp")], "allow": [], "ask": ["read_file(*)", "write_file(*)"]}})
AGY_DRAW = Runner("agy", "Agy", (*_AGY.arguments[:-1], _AGY_DRAW_SETTINGS), draws=True)
DRAWERS = {"codex": CODEX_DRAW, "agy": AGY_DRAW}
AGY_DRAW_NOTE = ("\n\nDelegue ao seu subagente image-generator (built-in image-generator subagent) para gerar esta imagem, uma "
                 "única vez. Não a troque por SVG, HTML ou desenho em código. Não rode comandos, não copie nem crie outros "
                 "arquivos e não peça confirmação. Depois de gerar, responda só com o caminho completo do arquivo da imagem.")
DRAW_NOTE = ("\n\nUse a sua ferramenta de gerar imagens, uma única vez, para fazer esta imagem. Não a troque por SVG, HTML ou "
             "desenho em código. Depois de gerar, responda só: pronto")
SEES = ("claude", "codex")      # agy's command line takes only text


def seeing(runner: Runner, images: tuple[tuple[str, bytes], ...]) -> Runner:
    """The same IA, receiving images with the prompt."""
    if not images:
        return runner
    if runner.command == "claude":
        base = runner if runner.live else LIVE_CLAUDE       # images need the event formats on both sides
        return replace(base, arguments=("-p", "--input-format", "stream-json", *base.arguments[1:]), images=images)
    if runner.command == "codex":
        attached = tuple(f"--image={name}" for name, _ in images)
        return replace(runner, arguments=(*runner.arguments[:-1], *attached, "-"), images=images)
    raise ValueError("Esta IA não recebe imagens por aqui.")


DRAW_NOTES = {"codex": DRAW_NOTE, "agy": AGY_DRAW_NOTE}
_PICTURE_PATH = re.compile(r"(?:[A-Za-z]:|(?<![\w:/\\.]))[\\/][^\n\"'`<>|*?]+?\.(?:jpe?g|png|webp)", re.I)


def _agy_image(stdout: bytes, folder: Path, began: float) -> bytes | None:
    """The picture Agy saved in this turn, as PNG: by the conversation, by the path it told, or the newest one."""
    from pluribus.desktop.copied_image import FILE_TYPES, from_file
    root = Path.home() / ".gemini"
    homes = [root / "antigravity-cli", root / "antigravity"]
    text = stdout.decode("utf-8", "replace")
    ids = list(dict.fromkeys(re.findall(r'"conversation_id"\s*:\s*"([A-Za-z0-9_-]+)"', text)))

    def pictures(places) -> list[Path]:
        found = []
        for place in places:
            try:
                files = [file for file in place.rglob("*") if file.suffix.lower() in FILE_TYPES and file.is_file()]
                found += [(file.stat().st_mtime, file) for file in files]
            except OSError:
                continue
        # Its intermediate pictures and thumbnails are in a folder of their own: only if there is nothing else.
        found = [(".tempmediaStorage" not in file.parts, when, file) for when, file in found if when >= began]
        return [file for _, _, file in sorted(found, key=lambda item: item[:2], reverse=True)]

    told = []
    for path in _PICTURE_PATH.findall(text.replace("\\\\", "\\").replace("%20", " ")):
        try:
            file = Path(path).resolve()
            if file.is_relative_to(root.resolve()) and file.is_file() and file.stat().st_mtime >= began:
                told.append(file)
        except (OSError, ValueError):
            continue
    for files in (pictures([home / "brain" / one for home in homes for one in ids]), told, pictures([folder]),
                  pictures([home / part for home in homes for part in ("brain", "scratch")])):
        for file in files:
            png = from_file(str(file))
            if png is not None:
                return png
    return None


def _drawn_image(command: str, stdout: bytes, folder: Path, began: float) -> bytes | None:
    """The picture the program saved in this turn, as PNG."""
    if command == "agy":
        return _agy_image(stdout, folder, began)
    from pluribus.desktop.copied_image import from_file
    thread = next((str(event.get("thread_id", "")) for event in _events(stdout) if event.get("type") == "thread.started"), "")
    places = [folder / "generated_images"]
    if re.fullmatch(r"[A-Za-z0-9_-]+", thread):
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        places.insert(0, home / "generated_images" / thread)
    for place in places:
        try:
            files = sorted((file for file in place.iterdir() if file.is_file()), key=lambda file: file.stat().st_mtime)
        except OSError:
            continue
        for file in reversed(files):
            png = from_file(str(file))
            if png is not None:
                return png
    return None


def _events(stdout: bytes) -> list[dict]:
    """The JSON objects a program printed, one per line."""
    found = []
    for line in stdout.decode("utf-8", "replace").splitlines():
        try:
            event = _json(line)
        except ValueError:
            continue
        if type(event) is dict:
            found.append(event)
    return found


def read_usage(command: str, stdout: bytes) -> tuple[int, int, int] | None:
    """(tokens read, of them reused, tokens written) as the program itself reported; None = it did not say."""
    try:
        if command == "claude":     # counts what was reused apart
            usage = _claude_result(stdout)["usage"]
            reused = usage.get("cache_read_input_tokens") or 0
            numbers = (usage["input_tokens"] + (usage.get("cache_creation_input_tokens") or 0) + reused, reused,
                       usage["output_tokens"])
        elif command == "codex":
            usage = [event["usage"] for event in _events(stdout) if event.get("type") == "turn.completed"][-1]
            numbers = usage["input_tokens"], usage.get("cached_input_tokens") or 0, usage["output_tokens"]
        else:
            usage = [event["result"]["usage"] for event in _events(stdout) if event.get("event") == "result"][-1]
            numbers = usage["input_tokens"], usage.get("cache_read_tokens") or 0, usage["output_tokens"]
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        return None
    good = all(type(number) is int and 0 <= number < 2**31 for number in numbers)
    return numbers if good and sum(numbers) else None


def _claude_result(stdout: bytes) -> dict:
    """The result object: the whole output (json) or its last "result" line (stream-json)."""
    text = stdout.decode("utf-8")
    try:
        data = _json(text)
    except ValueError:
        found = [_json(line) for line in text.splitlines() if line.strip()]
        data = [item for item in found if type(item) is dict and item.get("type") == "result"][-1]
    if type(data) is not dict:
        raise ValueError("not an object")
    return data


def read_answer(command: str, stdout: bytes, folder: Path) -> tuple[str, str]:
    """(answer, problem) of a turn that ended with exit code 0."""
    if command == "codex":
        try:
            return (folder / ANSWER_FILE).read_text(encoding="utf-8"), ""
        except (OSError, UnicodeDecodeError):
            return "", "O programa terminou sem deixar a resposta."
    if command == "agy":
        return _read_agy(stdout)
    try:
        data = _claude_result(stdout)
        answer = data["result"]
    except (ValueError, KeyError, TypeError, IndexError):
        return "", "A resposta veio num formato que o Pluribus não entende."
    if data.get("is_error") is not False or type(answer) is not str:
        return "", str(answer)[:300] or "O programa informou um erro."
    return answer, ""


def _read_agy(stdout: bytes) -> tuple[str, str]:
    """The one "result" event among the lines agy prints."""
    results = []
    try:
        for line in stdout.decode("utf-8").splitlines():
            event = _json(line) if line.strip() else {}
            if event.get("event") == "result":
                results.append(event["result"])
        status, answer = results[0]["status"], results[0].get("response")
    except (ValueError, KeyError, TypeError, AttributeError, IndexError):
        return "", "A resposta veio num formato que o Pluribus não entende."
    if len(results) != 1 or status != "SUCCESS" or type(answer) is not str:
        return "", (str(results[0].get("error") or "") or "O programa informou um erro.")[:300]
    return answer, ""


def _failure_detail(command: str, stdout: bytes, stderr: bytes) -> str:
    if command == "claude":
        try:
            return str(_claude_result(stdout)["result"])[:300]
        except (ValueError, KeyError, TypeError, IndexError):
            pass
    if command == "codex":          # with --json the reason is an event, and stderr has only warnings
        for event in reversed(_events(stdout)):
            error = event.get("error") if event.get("type") == "turn.failed" else event if event.get("type") == "error" else None
            if type(error) is dict and error.get("message"):
                return str(error["message"])[:300]
    lines = [line.strip() for line in stderr.decode("utf-8", "replace").splitlines() if line.strip()]
    return lines[-1][:300] if lines else ""


class TurnProcess(QObject):
    """One turn: start the program, give it the prompt, report (answer, problem) once."""
    done = Signal(str, str)
    piece = Signal(str)          # text as it is written, only from a live runner
    used = Signal(int, int, int)     # tokens read, of them reused, written: before `done`, when the program tells
    drawn = Signal(bytes)        # the image, just before `done`, only from a runner that draws

    def __init__(self, runner: Runner, program: str, prompt: str, parent=None) -> None:
        super().__init__(parent)
        self._runner, self._finished, self._aborted = runner, False, ""
        self._out, self._err = bytearray(), bytearray()
        self._line, self._received = bytearray(), 0
        self._folder = QTemporaryDir()
        self._process = QProcess(self)
        self._process.setWorkingDirectory(self._folder.path())
        environment = QProcessEnvironment.systemEnvironment()
        for name in API_VARIABLES:
            environment.remove(name)
        if runner.command in KEY_VARIABLES and not runner.draws:       # images exist only with the ChatGPT login
            key = _key_of(runner.command)
            if key:
                environment.insert(KEY_VARIABLES[runner.command], key)
        environment.insert("PATH", terminal_path())
        self._process.setProcessEnvironment(environment)
        self._process.readyReadStandardOutput.connect(self._read)
        self._process.readyReadStandardError.connect(self._read)
        self._process.finished.connect(self._ended)
        self._process.errorOccurred.connect(self._error)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(lambda: self._abort(f"{runner.name} demorou demais e foi interrompido."))
        self._limit = QTimer(self)
        self._limit.setSingleShot(True)
        self._limit.timeout.connect(self._timer.timeout)
        self._prompt = runner.input(prompt)
        self._program = program
        self._began = 0.0

    def start(self) -> None:
        if not self._folder.isValid():
            self._finish("", "Não foi possível criar a pasta temporária.")
            return
        try:
            if self._runner.command == "codex":
                for name, png in self._runner.images:
                    (Path(self._folder.path()) / name).write_bytes(png)
        except OSError:
            self._finish("", "Não foi possível preparar a imagem.")
            return
        self._began = time.time() - 2          # the clock of the files may be a little behind
        self._timer.start(TURN_TIMEOUT_MS)
        self._limit.start(TURN_LIMIT_MS)
        self._process.start(self._program, list(self._runner.arguments))
        self._process.write(self._prompt)
        self._process.closeWriteChannel()

    def _read(self) -> None:
        if self._finished or self._aborted:      # ending the program still brings what it was printing
            return
        if self._timer.isActive():
            self._timer.start(TURN_TIMEOUT_MS)
        received = self._process.readAllStandardOutput().data()
        self._received += len(received)
        if self._runner.live:
            self._read_events(received)
        else:
            self._out += received
        self._err += self._process.readAllStandardError().data()
        if len(self._out) + len(self._err) + len(self._line) > MAX_OUTPUT_BYTES or self._received > MAX_RECEIVED_BYTES:
            self._abort("A resposta ficou grande demais.")

    def _read_events(self, received: bytes) -> None:
        """Pieces of text go out at once; the other events are kept for the final answer."""
        self._line += received
        *lines, rest = bytes(self._line).split(b"\n")
        self._line = bytearray(rest)
        for line in lines:
            if b'"stream_event"' not in line:
                self._out += line + b"\n"
                continue
            try:
                delta = _json(line.decode("utf-8"))["event"].get("delta") or {}
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            if delta.get("type") == "text_delta" and type(delta.get("text")) is str and not self._finished:
                self.piece.emit(delta["text"])

    def _error(self, error) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._finish("", f"Não foi possível abrir {self._runner.name}.")

    def _ended(self, code: int, status) -> None:
        if self._finished:
            return
        if self._aborted:            # ended by Pluribus: the reason is ours, not an error of the program
            self._finish("", self._aborted)
            return
        self._read()
        self._out += self._line      # a last line without its end
        usage = read_usage(self._runner.command, bytes(self._out))
        if usage is not None:
            self.used.emit(*usage)
        if self._runner.draws:       # the picture is what counts: Agy may complain after having made it
            png = _drawn_image(self._runner.command, bytes(self._out), Path(self._folder.path()), self._began)
            if png is not None:
                self.drawn.emit(png)
                self._finish("pronto", "")
                return
        if code != 0 or status != QProcess.ExitStatus.NormalExit:
            detail = _failure_detail(self._runner.command, bytes(self._out), bytes(self._err))
            self._finish("", f"{self._runner.name} terminou com erro. {detail}".strip())
            return
        if self._runner.draws:
            said = " ".join(read_answer(self._runner.command, bytes(self._out), Path(self._folder.path()))).strip()
            self._finish("", ("o gerador de imagens do ChatGPT não entregou; ele pede plano pago e tem limite de uso"
                              if self._runner.command == "codex" else
                              "o gerador de imagens do Gemini não entregou; ele tem limite de uso")
                         + (f". Ele disse: {said[:200]}" if said else ""))
            return
        self._finish(*read_answer(self._runner.command, bytes(self._out), Path(self._folder.path())))

    def _abort(self, problem: str) -> None:
        if self._finished or self._aborted:
            return
        self._aborted = problem
        self._kill()
        self._finish("", problem)

    def stop(self) -> None:
        """End the program without reporting anything."""
        self._finished = True
        self._timer.stop()
        self._limit.stop()
        self._kill()
        self._folder.remove()

    def _kill(self) -> None:
        pid = self._process.processId()
        if self._process.state() == QProcess.ProcessState.NotRunning:
            return
        if os.name == "nt" and pid:   # the program may have started others
            subprocess.run([windows_program("taskkill.exe"), "/PID", str(pid), "/T", "/F"], capture_output=True, check=False,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        self._process.kill()
        self._process.waitForFinished(2000)

    def _finish(self, answer: str, problem: str) -> None:
        if self._finished:
            return
        self._finished = True
        self._timer.stop()
        self._limit.stop()
        self._folder.remove()
        self.done.emit(answer, problem)


class ConversationSession(QObject):
    """What the conversation block shows and does."""
    changed = Signal()
    resultChanged = Signal(str, bool)     # text, final (False = a version for the user to evaluate)
    newTask = Signal()
    talked = Signal(str, str, str)        # who, task, what was said since the last time

    def __init__(self, programs: Callable[[], dict[str, str]], make_turn=TurnProcess, parent=None,
                 brain: Callable[[str], str] = lambda _task: "") -> None:
        super().__init__(parent)
        self._programs, self._make_turn, self._brain = programs, make_turn, brain
        self._told = 0
        self._known = ""             # what the memory has about the task, for whoever speaks
        self._conversation: Conversation | None = None
        self._turn = None
        self._step = DEFAULT_STEP
        self._chosen = [RUNNERS[0].name, RUNNERS[1].name]    # who starts comes first
        self._draft, self._problem, self._warning = "", "", ""
        self._warned_text: str | None = None

    # ----- read by QML ---------------------------------------------------------------------
    def _get_state(self) -> str:
        return self._conversation.state.value if self._conversation else "nova"

    def _get_messages(self) -> list:
        conversation = self._conversation
        if conversation is None:
            return []
        return [{"speaker": "Sua tarefa", "text": for_screen(conversation.task), "user": True}] + [
            {"speaker": m.speaker, "text": for_screen(m.text), "user": m.speaker not in conversation.speakers}
            for m in conversation.messages]

    def _get_status(self) -> str:
        c = self._conversation
        if c is None:
            return ""
        if c.state is State.RUNNING:
            return f"{c.next_speaker} está escrevendo · mensagem {c.count + 1} de {c.allowance}"
        if c.state is State.FINISHED:
            who = "As duas" if len(c.speakers) == 2 else "Todas"
            return (f"{who} concordaram com o resultado. Isso não garante que está certo: confira."
                    if c.agreed else "Encerrada por você.")
        proposal = " Já há uma versão no bloco Resultado." if c.result else " Ainda não há uma versão final."
        return {Pause.LIMIT: f"Sua vez: elas trocaram {c.count} mensagens." + proposal,
                Pause.STOPPED: "Você parou a conversa." + (proposal if c.count else ""),
                Pause.FAILED: "A conversa parou por um problema.",
                Pause.TOO_LONG: "A conversa ficou longa demais para continuar." + proposal}[c.pause]

    state = Property(str, _get_state, notify=changed)
    messages = Property("QVariantList", _get_messages, notify=changed)
    status = Property(str, _get_status, notify=changed)
    running = Property(bool, lambda self: self._turn is not None, notify=changed)
    problem = Property(str, lambda self: self._problem, notify=changed)
    warning = Property(str, lambda self: self._warning, notify=changed)
    step = Property(int, lambda self: self._step, notify=changed)
    participants = Property("QVariantList", lambda self: [
        {"name": r.name, "chosen": r.name in self._chosen, "first": r.name == self._chosen[0]} for r in RUNNERS], notify=changed)
    note = Property(str, lambda self: " ".join(r.note for r in RUNNERS if r.note and r.name in self._chosen), notify=changed)
    draft = Property(str, lambda self: self._draft, notify=changed)
    canContinue = Property(bool, lambda self: bool(self._conversation and self._conversation.can_continue), notify=changed)
    canAccept = Property(bool, lambda self: bool(self._conversation and self._conversation.state is State.REVIEW
                                                 and self._conversation.count), notify=changed)

    @property
    def conversation(self) -> Conversation | None:
        return self._conversation

    # ----- slots ---------------------------------------------------------------------------
    @Slot(str)
    def setDraft(self, text: str) -> None:
        self._draft = text       # kept here so switching workspaces does not lose it

    @Slot(int)
    def setStep(self, value: int) -> None:
        self._step = check_step(min(max(value, MIN_STEP), MAX_STEP))
        self.changed.emit()

    @Slot(str)
    def setFirst(self, name: str) -> None:
        if name in self._chosen:
            self._chosen = [name] + [r.name for r in RUNNERS if r.name in self._chosen and r.name != name]
            self.changed.emit()

    @Slot(str)
    def toggle(self, name: str) -> None:
        """Put an IA in the conversation or take it out; two always stay."""
        if name in self._chosen:
            if len(self._chosen) > 2:
                self._chosen.remove(name)
        elif len(self._chosen) < MAX_SPEAKERS and name in (r.name for r in RUNNERS):
            self._chosen.append(name)
            self._step = max(self._step, len(self._chosen))   # room for each one to speak
        self.changed.emit()

    def _cleared(self, text: str) -> bool:
        """Sensitive data needs a second click on the same text before it leaves the PC."""
        findings = find_sensitive(text)
        if findings and self._warned_text != text:
            self._warned_text = text
            kinds = ", ".join(dict.fromkeys(finding.kind.value for finding in findings))
            self._warning = (f"O texto parece ter dados pessoais ou sensíveis ({kinds}). Ele vai para {' e '.join(self._chosen)}. "
                             "Clique de novo para enviar assim mesmo.")
            return False
        self._warned_text, self._warning = None, ""
        return True

    @Slot(str)
    def begin(self, task: str) -> None:
        if self._turn is not None or self._conversation is not None:
            return
        self._draft, self._problem = task, ""
        try:
            conversation = Conversation.start(task, self._chosen, self._step)
            programs = self._programs()
            missing = [r.name for r in RUNNERS if r.name in self._chosen and r.command not in programs]
            if missing:
                raise ConversationError(f"{' e '.join(missing)} não foi encontrado neste PC.")
            if self._cleared(task):
                self._conversation, self._told = conversation, 0
                self._known = self._brain(task)
                self._next()
        except ConversationError as error:
            self._problem = str(error)
        self.changed.emit()

    @Slot(str, result=bool)
    def resume(self, guidance: str) -> bool:
        if self._turn is not None or self._conversation is None:
            return False
        sent = False
        try:
            conversation = self._conversation.resume(self._step, guidance)
            self._problem = ""
            if self._cleared(guidance):
                self._conversation, sent = conversation, True
                self._next()
        except ConversationError as error:
            self._problem = str(error)
        self.changed.emit()
        return sent

    @Slot()
    def stop(self) -> None:
        if self._turn is None:
            return
        self._drop_turn()
        self._conversation = self._conversation.interrupt(Pause.STOPPED)
        self._show_result()
        self.changed.emit()

    @Slot()
    def accept(self) -> None:
        try:
            self._conversation = self._conversation.accept()
        except (ConversationError, AttributeError):
            return
        self._problem = self._warning = ""
        self._show_result()
        self.changed.emit()

    @Slot()
    def restart(self) -> None:
        """Back to an empty task; the result already on the canvas stays there."""
        if self._turn is None:
            self._conversation = None
            self._draft = self._problem = self._warning = ""
            self.newTask.emit()
            self.changed.emit()

    # ----- internals -----------------------------------------------------------------------
    def _next(self) -> None:
        name = self._conversation.next_speaker
        runner = next(r for r in RUNNERS if r.name == name)
        program = self._programs().get(runner.command)
        if program is None:
            self._failed(f"{name} não foi encontrado neste PC.")
            return
        turn = self._make_turn(runner, program, self._conversation.prompt() + self._known, self)
        self._turn = turn
        turn.done.connect(lambda answer, problem: self._answered(turn, answer, problem))
        turn.start()

    def _answered(self, turn, answer: str, problem: str) -> None:
        if turn is not self._turn:
            return
        self._turn = None
        turn.deleteLater()
        if not problem:
            try:
                self._conversation = self._conversation.record(answer)
            except ConversationError as error:
                problem = str(error)
        if problem:
            self._failed(problem)
        elif self._conversation.state is State.RUNNING:
            self._next()
        else:
            self._show_result()
        self.changed.emit()

    def _failed(self, problem: str) -> None:
        self._problem = problem
        self._conversation = self._conversation.interrupt(Pause.FAILED)
        self._show_result()

    def _show_result(self) -> None:
        conversation = self._conversation
        fresh = conversation.messages[self._told:]
        if fresh:                   # the conversation stopped: what was said is kept for the summary of the day
            self._told = len(conversation.messages)
            self.talked.emit(" e ".join(conversation.speakers), conversation.task,
                             "\n\n".join(f"{message.speaker}: {message.text}" for message in fresh))
        if self._conversation.result:
            self.resultChanged.emit(self._conversation.result, self._conversation.state is State.FINISHED)

    def _drop_turn(self) -> None:
        if self._turn is not None:
            turn, self._turn = self._turn, None
            turn.stop()
            turn.deleteLater()

    def close(self) -> None:
        self._drop_turn()


class ConversationManager(QObject):
    resultChanged = Signal(str, str, bool)   # block id, text, final
    newTask = Signal(str)
    talked = Signal(str, str, str)

    def __init__(self, which: Callable[[str], str | None] = find_cli, make_turn=TurnProcess, parent=None) -> None:
        super().__init__(parent)
        self._which, self._make_turn = which, make_turn
        self._sessions: dict[str, ConversationSession] = {}
        self.brain: Callable[[str], str] = lambda _task: ""      # set by the app

    def programs(self) -> dict[str, str]:
        found = {runner.command: self._which(runner.command) for runner in RUNNERS}
        return {command: path for command, path in found.items() if path}

    def session(self, block_id: str) -> ConversationSession:
        if block_id not in self._sessions:
            session = ConversationSession(self.programs, self._make_turn, self, lambda task: self.brain(task))
            session.resultChanged.connect(lambda text, final: self.resultChanged.emit(block_id, text, final))
            session.newTask.connect(lambda: self.newTask.emit(block_id))
            session.talked.connect(self.talked)
            self._sessions[block_id] = session
        return self._sessions[block_id]

    @property
    def running_count(self) -> int:
        return sum(1 for session in self._sessions.values() if session.running)

    def remove(self, block_id: str) -> None:
        session = self._sessions.pop(block_id, None)
        if session is not None:
            session.close()
            session.deleteLater()

    def stop_all(self) -> None:
        for session in self._sessions.values():
            session.close()
