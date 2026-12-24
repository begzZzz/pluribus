"""The two buttons of the end of the day (1.0): "Resumo do dia" and "Atualizar as IAs".

One IA writes what was done and learned; the user reads, changes and saves it in the diary of the brain.
Then each IA says what to add to its own general context; the user agrees once, and only lines are added.
Nothing is written before the click, and each save can be undone.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Mapping

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from pluribus.memory import MemoryService
from pluribus.memory.ia_context import PLATFORMS, ia_contexts
from pluribus.memory.keeper import BrainKeeper, KeeperError, long_date
from pluribus.orchestration.brain import AreaLevel, level_for
from pluribus.orchestration.day import (
    DayLog, clean_digest, context_prompt, dated, day_of, digest_prompt, gather, new_context, parse_additions, since,
)
from pluribus.orchestration.sensitive import find_sensitive

log = logging.getLogger(__name__)
WAIT_SECONDS = 180         # usual: 10 to 60 seconds
NO_BRAIN = "Escolha a pasta do cérebro antes, em Cérebro."


@dataclass
class DayContext:
    ai: object
    memory: Callable[[], MemoryService]
    area_levels: Callable[[], Mapping[str, AreaLevel]]
    keeper: Callable[[], BrainKeeper]
    names: Callable[[], dict[str, str]]
    log: DayLog
    demands: object = None              # DemandStore
    chats: object = None                # ChatStore
    copy: Callable[[str], None] = lambda _text: None
    clock: Callable[[], datetime] = datetime.now


class DayBridge(QObject):
    """stage: idle · writing · review · saved · asking · additions · taught · nothing"""
    changed = Signal()
    saved = Signal(str, str, str)       # path, reason, save id
    ready = Signal(str)                 # something waits for the user, who may be on another page

    def __init__(self, context: DayContext, parent=None) -> None:
        super().__init__(parent)
        self._context = context
        self._stage, self._open, self._note, self._error = "idle", False, "", ""
        self._text, self._author, self._until = "", "", ""
        self._requests: dict[str, object] = {}
        self._tried: list[str] = []
        self._prompt = ""
        self._ias: list[dict] = []
        self._undo: dict[str, dict] = {}
        self._lessons: dict[str, list[str]] = {}        # IA -> the summaries it is learning now
        self._basis = self._writing = ""
        self._waited = 0
        self._clock = QTimer(self)
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self._tick)
        context.log.prune(context.clock())
        state = context.log.state()
        if state["draft"]:              # it was written and not saved before the app closed
            self._stage, self._text, self._author, self._until = "review", state["draft"], state["author"], state["until"]
            self._note = "Este resumo ficou esperando você."

    # ----- the screen ------------------------------------------------------------------------------------
    def _get_state(self) -> dict:
        state = self._context.log.state()
        warning = ""
        if self._stage in ("review", "additions"):
            text = self._text if self._stage == "review" else "\n".join(ia["text"] for ia in self._ias if ia["use"])
            kinds = dict.fromkeys(f"{found.kind.value}: {found.value}" for found in find_sensitive(text))
            warning = f"Confira antes de guardar: {'; '.join(list(kinds)[:4])}." if kinds else ""
        return {"stage": self._stage, "open": self._open, "note": self._note, "error": self._error, "text": self._text,
                "warning": warning, "ias": [dict(ia) for ia in self._ias], "busy": self.working,
                "waiting": len(state["pending"]) or len(state["missed"]),
                "goOn": self._goes_on(),
                "digestLabel": {"writing": "Escrevendo…", "review": "Ver o resumo"}.get(self._stage, "Resumo do dia"),
                "teachLabel": {"asking": "Perguntando…", "additions": "Ver novidades"}.get(self._stage, "Atualizar as IAs")}

    state = Property("QVariantMap", _get_state, notify=changed)

    def _goes_on(self) -> str:
        """The label of the button that stops waiting; "" while nobody has answered."""
        late = [ia["name"] for ia in self._ias if ia["id"] in self._requests]
        return f"Seguir sem {' e '.join(late)}" if self._stage == "asking" and any(ia["state"] == "done" for ia in self._ias) else ""

    @property
    def working(self) -> bool:
        return bool(self._requests)

    def _show(self, stage: str, note: str = "", error: str = "") -> None:
        self._stage, self._note, self._error, self._open = stage, note, error, True
        self.changed.emit()

    def _name(self, platform_id: str) -> str:
        return self._context.names().get(platform_id, platform_id)

    @Slot()
    def hide(self) -> None:
        """The work goes on; the button of the home opens it again."""
        self._open = False
        if self._stage in ("saved", "taught", "nothing"):
            self._stage = "idle"
        self.changed.emit()

    @Slot()
    def cancel(self) -> None:
        requests, self._requests = self._requests, {}
        for request in requests.values():
            request.cancel()
        self._clock.stop()
        self._stage, self._open = "idle", False
        self.changed.emit()

    @Slot()
    def discard(self) -> None:
        if self._stage == "review":
            self._context.log.keep_state(draft="", author="", until="")
            self._text = ""
        self._ias = []
        self.cancel()

    def close(self) -> None:
        self._clock.stop()
        for request in self._requests.values():
            request.cancel()
        self._requests = {}

    # ----- 1. the summary of the day ------------------------------------------------------------------------
    @Slot()
    def digest(self) -> None:
        """Start it, or show the one in progress."""
        if self.working or self._stage in ("review", "additions"):
            self._open = True
            self.changed.emit()
            return
        memory = self._context.memory()
        if not memory.configured:
            self._show("nothing", error=NO_BRAIN)
            return
        now = self._context.clock()
        start = since(now, self._context.log.state()["last"])
        try:
            keeper = self._context.keeper()
            material = gather(start, self._context.demands, self._context.chats, self._context.log, keeper, memory.read)
            already = self._diary_of(keeper, now)
        except (OSError, UnicodeError, ValueError, KeeperError):
            log.exception("Resumo do dia não preparado")
            self._show("nothing", error="Não foi possível reunir o que aconteceu hoje.")
            return
        if not material.text:
            self._show("nothing", f"Nada novo desde {start:%d/%m às %H:%M}. O resumo junta as demandas, as conversas com o assistente e o "
                                  "que as IAs falam entre si.")
            return
        self._prompt, self._tried = digest_prompt(material, start, now, already), []
        self._until = now.isoformat(timespec="seconds")
        self._basis = f"De {start:%d/%m às %H:%M} até agora: {material.summary}."
        self._write()

    def _diary_of(self, keeper: BrainKeeper, now: datetime) -> str:
        path = keeper.diary_path(day_of(now))
        memory = self._context.memory()
        if level_for(path.split("/")[0], self._context.area_levels()) is not AreaLevel.FREE or not (memory.root / path).is_file():
            return ""
        return memory.read(path)

    def _write(self) -> None:
        platform_id = self._context.ai.choose("resumo", exclude=tuple(self._tried))
        request = self._context.ai.ask(platform_id, self._prompt) if platform_id else None
        if request is None:
            self._show("nothing", error="Nenhuma IA conseguiu escrever o resumo agora. Nada se perdeu: tente de novo mais tarde."
                       if self._tried else "Nenhuma IA deste PC está disponível. Confira em Inteligências.")
            return
        self._requests = {platform_id: request}
        request.done.connect(lambda answer, problem: self._written(request, platform_id, answer, problem))
        self._writing = self._name(platform_id)
        self._start_clock()
        self._show("writing", f"{self._writing} está escrevendo. {self._basis}")

    def _written(self, request, platform_id: str, answer: str, problem: str) -> None:
        if self._requests.get(platform_id) is not request:
            return
        self._requests = {}
        self._clock.stop()
        text = "" if problem else clean_digest(answer)
        if not text:
            self._tried.append(platform_id)
            was_open = self._open
            self._write()
            self._open = was_open or self._stage == "nothing"
            self.changed.emit()
            return
        self._text, self._author = text, self._name(platform_id)
        self._context.log.keep_state(draft=text, author=self._author, until=self._until)
        self._stage, self._error = "review", ""
        self._note = f"Escrito por {self._author}. {self._basis}"
        self.changed.emit()
        self.ready.emit("O resumo do dia está pronto para você conferir.")

    @Slot(str)
    def setText(self, text: str) -> None:
        """What the user types; kept, so closing the app does not lose it. No `changed`: the field already has it."""
        if self._stage == "review" and text != self._text:
            self._text = text
            self._context.log.keep_state(draft=text)

    @Slot()
    def saveDigest(self) -> None:
        if self._stage != "review":
            return
        if not self._text.strip():
            self._error = "O resumo está vazio."
            self.changed.emit()
            return
        now, before = self._context.clock(), self._context.log.state()
        try:
            made = datetime.fromisoformat(self._until)
        except ValueError:
            made = now
        try:
            result = self._context.keeper().add_to_diary(day_of(made), self._text, self._author, now)
        except (KeeperError, OSError, UnicodeError, ValueError) as error:
            self._fail(error)
            return
        pending = before["pending"] + [result.path] * (result.path not in before["pending"])
        self._context.log.keep_state(last=made.isoformat(timespec="seconds"), pending=pending, draft="", author="", until="")
        self._undo[result.save_id] = before
        self._text = ""
        self._show("saved", f"Guardado em {result.path}.")
        self.saved.emit(result.path, result.reason, result.save_id)

    def _fail(self, error: Exception) -> None:
        if not isinstance(error, KeeperError):
            log.exception("Falha ao guardar no cérebro")
        self._error = str(error) if isinstance(error, KeeperError) else "Não foi possível guardar. Nada foi alterado."
        self.changed.emit()

    def on_undone(self, save_id: str) -> None:
        """The save was undone: the summary waits again, or the IAs are again to be updated."""
        before = self._undo.pop(save_id, None)
        if before is None:
            return
        self._context.log.keep_state(**before)
        if before["draft"] and not self.working and self._stage not in ("review", "additions"):
            self._stage, self._text, self._author, self._until = "review", before["draft"], before["author"], before["until"]
            self._note = "Você desfez a gravação. O resumo continua aqui."
        self.changed.emit()

    # ----- 2. the general context of each IA --------------------------------------------------------------------
    @Slot()
    def teach(self) -> None:
        if self.working or self._stage == "additions":
            self._open = True
            self.changed.emit()
            return
        if self._stage == "review":
            self._show("review", "Guarde este resumo primeiro. Depois as IAs aprendem com ele.")
            return
        memory = self._context.memory()
        if not memory.configured:
            self._show("nothing", error=NO_BRAIN)
            return
        state, levels = self._context.log.state(), self._context.area_levels()
        known = ia_contexts(memory.documents())
        texts: dict[str, str] = {}
        for path in dict.fromkeys(state["pending"] + [path for paths in state["missed"].values() for path in paths]):
            try:
                texts[path] = memory.read(path)
            except (OSError, UnicodeError, ValueError):
                log.warning("Resumo do dia fora do lugar")
        # Only who answers from this PC: nobody waits for an IA that cannot answer.
        self._lessons = {}
        for platform_id in PLATFORMS:
            paths = [path for path in dict.fromkeys(state["missed"].get(platform_id, []) + state["pending"]) if path in texts]
            if paths and self._context.ai.available(platform_id):
                self._lessons[platform_id] = paths
        if not self._lessons:
            self._show("nothing", "Nenhuma IA deste PC está disponível. Confira em Inteligências." if texts else
                       "As IAs já receberam o último resumo. Faça o resumo do dia para ter o que ensinar.")
            return
        closed = next((known[pid].category for pid in self._lessons if pid in known
                       and level_for(known[pid].category, levels) is AreaLevel.LOCAL_ONLY), None)
        if closed:
            self._show("nothing", error=f"A pasta {closed} está como “Nunca sai do PC”, e cada IA precisa ler o próprio contexto para "
                                        "não repetir. Mude isso em Cérebro.")
            return
        self._ias, self._requests = [], {}
        for platform_id, paths in self._lessons.items():
            ia = {"id": platform_id, "name": self._name(platform_id), "state": "waiting", "text": "", "use": True, "note": ""}
            self._ias.append(ia)
            self._ask(ia, "\n\n".join(texts[path] for path in paths))
        self._show("asking")
        self._start_clock()
        self._after()

    def _ask(self, ia: dict, digests: str) -> None:
        try:
            current = self._context.keeper().ia_context(ia["id"])
        except (OSError, UnicodeError, ValueError):
            self._missed(ia, "O arquivo de contexto não pôde ser lido.")
            return
        request = self._context.ai.ask(ia["id"], context_prompt(ia["name"], current, digests))
        if request is None:
            self._missed(ia, "Não respondeu agora.")
            return
        self._requests[ia["id"]] = request
        request.done.connect(lambda answer, problem: self._told(request, ia, answer, problem))

    @staticmethod
    def _missed(ia: dict, why: str) -> None:
        ia.update(state="failed", use=False, note=f"{why} Este resumo fica guardado para ela na próxima vez.")

    def _told(self, request, ia: dict, answer: str, problem: str) -> None:
        if self._requests.get(ia["id"]) is not request:
            return
        del self._requests[ia["id"]]
        lines = None if problem else parse_additions(answer)
        if lines is None:
            self._missed(ia, "Não conseguiu responder." if problem else "A resposta veio fora do formato.")
        else:
            ia.update(state="done", text="\n".join(lines), use=bool(lines),
                      note="" if lines else "Nada novo: o contexto dela já diz tudo isso.")
        self._after()

    @Slot()
    def goOn(self) -> None:
        """The user does not want to wait for the slow ones."""
        if self._stage == "asking":
            self._drop("Você seguiu sem ela.")

    def _drop(self, why: str) -> None:
        requests, self._requests = self._requests, {}
        for ia in self._ias:
            if ia["id"] in requests:
                requests[ia["id"]].cancel()
                self._missed(ia, why)
        self._after()

    def _left(self) -> dict[str, list[str]]:
        """What each IA that did not answer still has to learn."""
        return {ia["id"]: self._lessons[ia["id"]] for ia in self._ias if ia["state"] != "done"}

    def _after(self) -> None:
        if self._requests:
            self._tell_wait()
            return
        self._clock.stop()
        if all(ia["state"] == "failed" for ia in self._ias):
            self._ias = []
            self._show("nothing", error="Nenhuma IA respondeu agora. O resumo está guardado: tente de novo mais tarde.")
            return
        if not any(ia["text"] for ia in self._ias):
            missed = self._left()
            self._context.log.keep_state(pending=[], missed=missed)
            names = ", ".join(ia["name"] for ia in self._ias if ia["id"] in missed)
            self._ias = []
            self._show("taught", "Nenhuma mudança: o contexto delas já dizia tudo o que está no resumo."
                       + (f" Faltou {names}, que não respondeu." if names else ""))
            return
        self._stage, self._error = "additions", ""
        self._note = "Estas linhas entram no fim do contexto de cada IA. Nada do que já existe é apagado."
        self.changed.emit()
        self.ready.emit("As IAs disseram o que falta no contexto delas. Confira.")

    # ----- waiting ---------------------------------------------------------------------------------------------
    def _start_clock(self) -> None:
        self._waited = 0
        self._clock.start()

    def _tick(self) -> None:
        self._waited += 1
        if self._waited >= WAIT_SECONDS:
            if self._stage == "asking":
                self._drop("Demorou demais.")
            elif self._stage == "writing":
                ((platform_id, request),) = self._requests.items()
                request.cancel()
                self._written(request, platform_id, "", "demorou demais")
            return
        self._tell_wait()

    def _tell_wait(self) -> None:
        if self._stage == "asking":
            self._note = "Cada IA lê o próprio contexto e o resumo, e diz o que falta.\n" + " · ".join(
                f"{ia['name']}: " + {"done": "pronto", "failed": "não respondeu"}.get(ia["state"], f"escrevendo há {self._waited} s")
                for ia in self._ias)
        elif self._stage == "writing":
            self._note = f"{self._writing} está escrevendo há {self._waited} s. {self._basis}"
        self.changed.emit()

    @Slot(str, str)
    def setLines(self, platform_id: str, text: str) -> None:
        for ia in self._ias:
            if ia["id"] == platform_id:
                ia["text"] = text

    @Slot(str, bool)
    def use(self, platform_id: str, wanted: bool) -> None:
        for ia in self._ias:
            if ia["id"] == platform_id:
                ia["use"] = wanted
        self.changed.emit()

    @Slot(str)
    def copyFor(self, platform_id: str) -> None:
        """For the memory of the official app, which Pluribus cannot reach."""
        ia = next((ia for ia in self._ias if ia["id"] == platform_id), None)
        if ia is None or not ia["text"].strip():
            return
        self._context.copy("Guarde isto na sua memória sobre mim, sem apagar nada do que você já sabe. Se algo contradisser o que você "
                           "tem, me avise e fique com o mais recente:\n\n" + dated(ia["text"], self._context.clock()))
        ia["note"] = f"Copiado. Cole numa conversa do app: {ia['name']} guarda na memória dele."
        self.changed.emit()

    @Slot()
    def saveLessons(self) -> None:
        if self._stage != "additions":
            return
        now, before = self._context.clock(), self._context.log.state()
        lines = {ia["id"]: dated(ia["text"], now) for ia in self._ias if ia["use"] and dated(ia["text"], now)}
        if not lines:
            self._error = "Marque ao menos uma IA com algo para guardar."
            self.changed.emit()
            return
        try:
            result = self._context.keeper().teach(lines, {pid: new_context(self._name(pid), long_date(now)) for pid in lines}, now)
        except (KeeperError, OSError, UnicodeError, ValueError) as error:
            self._fail(error)
            return
        self._context.log.keep_state(pending=[], missed=self._left())
        self._undo[result.save_id] = before
        names = [self._name(pid) for pid in lines]
        self._ias = []
        self._show("taught", f"Contexto atualizado: {', '.join(names)}. Vale já na próxima pergunta, demanda ou terminal.")
        self.saved.emit(result.path, result.reason, result.save_id)

    # ----- by voice or text, from the assistant --------------------------------------------------------------------
    def from_assistant(self, teach: bool) -> str:
        (self.teach if teach else self.digest)()
        return self._error or {
            "writing": "Estou juntando o seu dia. Mostro o resumo quando ficar pronto.",
            "review": "O resumo está na tela, esperando você guardar.",
            "asking": "Perguntei a cada IA o que falta no contexto dela. Mostro quando ficar pronto.",
            "additions": "Está na tela o que cada IA quer acrescentar."}.get(self._stage, self._note)
