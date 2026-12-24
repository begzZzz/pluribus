"""The assistant on the home screen (1.0): text and voice, instant commands, and the right IA.

What the screen shows is what is really happening: "ouvindo" means the microphone is open,
"pensando" means an IA's program is running, "falando" means Windows is reading aloud.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Callable, Mapping

from PySide6.QtCore import Property, QObject, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QGuiApplication

from pluribus.assistant.chat import (
    MAX_MESSAGE_CHARS, Chat, ChatStore, Message, build_prompt, for_speech, parse_reply, proposal_label,
)
from pluribus.assistant.intents import HELP_TEXT, Action, Command, clean, parse, yes_or_no
from pluribus.assistant.speech import SentenceFeed
from pluribus.desktop.attachments import AttachmentError, as_material, read_attachment
from pluribus.desktop.screen_text import for_screen
from pluribus.desktop.voice import MODEL_NOTE, Voice
from pluribus.memory import MemoryService
from pluribus.memory.retrieval import BrainContext, context_for, search_local
from pluribus.orchestration.brain import AreaLevel
from pluribus.orchestration.sensitive import find_sensitive

log = logging.getLogger(__name__)
tempos = logging.getLogger("pluribus.tempos")      # only durations, never text
tempos.setLevel(logging.INFO)
PAUSED_BY_USER = "Você pausou a execução."
_WEEKDAYS = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo")
_VOICE_LABELS = {"listening": "Ouvindo. Pode falar.", "hearing": "Ouvindo você…",
                 "transcribing": "Entendendo o que você disse…", "speaking": "Falando"}


@dataclass
class AssistantContext:
    memory: Callable[[], MemoryService]
    area_levels: Callable[[], Mapping[str, AreaLevel]]
    names: Callable[[], dict[str, str]]                  # every platform: id -> name
    ai: "object"                                         # AiService
    demand: Callable[[], dict]                           # FlowBridge.summary()
    start_demand: Callable[[str], tuple[bool, str]]      # (started, what to say)
    open_app: Callable[[str], tuple[bool, str]]
    open_page: Callable[[str], None]
    keep: Callable[[str, str], None]
    store: ChatStore | None = None
    choose_files: Callable[[], list[str]] = lambda: []
    clock: Callable[[], datetime] = datetime.now
    inbox: Callable[[], list[str]] = lambda: []          # the titles of what waits for the user
    saved_ia: Callable[[], str] = lambda: "auto"
    save_ia: Callable[[str], None] = lambda _pid: None
    demand_do: Callable[[Action], str] = lambda _action: "Não disponível agora."      # "" = done, or what to say
    delivery: Callable[[], str] = lambda: ""                     # the text of the finished demand
    save_image: Callable[[bytes], str] = lambda _png: ""         # name of the file, "" = it was not possible
    image_path: Callable[[str], str] = lambda _name: ""          # "" = the file is not there any more
    copy_image: Callable[[str], str] = lambda _name: ""          # both say what happened
    export_image: Callable[[str], str] = lambda _name: ""
    name: Callable[[], str] = lambda: "Pluribus"                 # what the user calls the assistant
    call_user: Callable[[str], None] = lambda _text: None        # the user may be on another page
    day: Callable[[bool], str] = lambda _teach: "Não disponível agora."      # the two buttons of the end of the day


class AssistantBridge(QObject):
    messagesChanged = Signal()
    stateChanged = Signal()
    levelChanged = Signal()
    historyChanged = Signal()
    partialChanged = Signal()

    def __init__(self, context: AssistantContext, voice: Voice | None = None, parent=None) -> None:
        super().__init__(parent)
        self._context = context
        self._voice = voice
        self._chat = Chat.new(context.clock())
        self._request = None
        self._drawing = False
        self._level = 0.0
        self._notice = self._warning = ""
        self._warned = ""
        self._attachments: list[tuple[str, str]] = []
        self._confirmed: set[str] = set()       # "Com confirmação" files the user allowed in this chat
        self._talking = False                   # voice conversation: listens again after answering
        self._spoken_turn = False
        self._tried: list[str] = []
        self._asked_for = ""
        self._asking_voice = False              # the user must accept the voice installation
        self._listen_when_ready = False
        self._keeping: int | None = None
        self._feed = SentenceFeed()             # the answer being written
        self._spoke = False                     # part of it was already said
        self._following = ""                    # the demand asked from here: told when it ends or needs the user
        self._follow_aloud = False
        self._told = ""
        self._wants_advice = self._advice_aloud = False
        self._png: bytes | None = None          # the image of the request in progress
        self._look = QTimer(self)               # a demand passes through several states at once: look when it settles
        self._look.setSingleShot(True)
        self._look.setInterval(400)
        self._look.timeout.connect(self._tell_demand)
        context.ai.changed.connect(self.stateChanged)
        if voice is not None:
            voice.stateChanged.connect(self._on_voice_state)
            voice.levelChanged.connect(self._on_level)
            voice.phrase.connect(self._on_phrase)
            voice.silence.connect(self._on_silence)
            voice.spoken.connect(self._on_spoken)
            voice.problem.connect(self._on_voice_problem)

    # ----- read by QML ---------------------------------------------------------------------------
    def _get_messages(self) -> list:
        last = self._chat.last_answer()
        return [{"role": m.role, "text": for_screen(m.text), "author": self._signature(m), "files": list(m.files),
                 "waiting": list(m.waiting_files) if i == last else [], "kept": m.kept, "index": i,
                 "proposal": proposal_label(m.proposal), "proposalText": for_screen(m.proposal_text),
                 "optimize": bool(m.optimize),
                 "image": self._image_url(m.image), "imageLost": bool(m.image) and not self._image_url(m.image)}
                for i, m in enumerate(self._chat.messages)]

    def _signature(self, message: Message) -> str:
        """The assistant always answers by its own name; which IA wrote stays in sight."""
        name = self._context.name()
        if message.role == "system":
            return name
        return f"{name} · {message.author}" if message.author in self._context.names().values() else message.author

    def rename(self) -> None:
        self.messagesChanged.emit()

    def _image_url(self, name: str) -> str:
        path = self._context.image_path(name) if name else ""
        return QUrl.fromLocalFile(path).toString() if path else ""

    def _get_phase(self) -> str:
        voice = self._voice.state if self._voice is not None else "off"
        if self._request is not None and voice != "speaking":
            return "thinking"
        return voice if voice in ("listening", "hearing", "transcribing", "speaking", "preparing") else "idle"

    def _get_status(self) -> str:
        phase = self._get_phase()
        if phase == "thinking" and self._drawing:
            return f"{self._name(self._request.platform_id)} está gerando a imagem. Leva 1 ou 2 minutos."
        if phase == "thinking":
            return f"{self._name(self._request.platform_id)} está pensando…"
        if phase == "preparing":
            return "Preparando a voz. Na primeira vez pode levar alguns minutos."
        if phase in _VOICE_LABELS:
            return _VOICE_LABELS[phase]
        if not self._context.ai.programs():
            return "Nenhuma IA de linha de comando foi encontrada. Os comandos rápidos funcionam."
        return "Pronto"

    def _get_ias(self) -> list:
        chosen = self._context.saved_ia()
        items = [{"id": "auto", "name": "Automático", "chosen": chosen == "auto", "state": "", "detail":
                  "O Pluribus escolhe a IA mais indicada para cada pergunta."}]
        for platform_id, name in self._context.names().items():
            state, detail = self._context.ai.state(platform_id)
            if state != "assisted":
                items.append({"id": platform_id, "name": name, "chosen": chosen == platform_id, "state": state,
                              "detail": detail})
        return items

    messages = Property("QVariantList", _get_messages, notify=messagesChanged)
    phase = Property(str, _get_phase, notify=stateChanged)
    status = Property(str, _get_status, notify=stateChanged)
    ias = Property("QVariantList", _get_ias, notify=stateChanged)
    partial = Property(str, lambda self: self._feed.shown if self._request is not None else "", notify=partialChanged)
    level = Property(float, lambda self: self._level, notify=levelChanged)
    notice = Property(str, lambda self: self._notice, notify=stateChanged)
    warning = Property(str, lambda self: self._warning, notify=stateChanged)
    talking = Property(bool, lambda self: self._talking, notify=stateChanged)
    attachments = Property("QVariantList", lambda self: [name for name, _ in self._attachments], notify=stateChanged)
    voiceAvailable = Property(bool, lambda self: self._voice is not None, constant=True)
    askingVoice = Property(bool, lambda self: self._asking_voice, notify=stateChanged)
    voiceNote = Property(str, lambda self: (
        "Para ouvir você sem mandar áudio para fora do PC, o Pluribus instala um componente de transcrição e baixa "
        f"o modelo de voz ({MODEL_NOTE}), uma única vez. A resposta é lida pela voz do Windows."), constant=True)
    history = Property("QVariantList", lambda self: self._context.store.list() if self._context.store else [],
                       notify=historyChanged)

    @property
    def chat(self) -> Chat:
        return self._chat

    @property
    def working(self) -> bool:
        return self._request is not None

    def _name(self, platform_id: str) -> str:
        return self._context.names().get(platform_id, platform_id)

    # ----- keeping the conversation ------------------------------------------------------------------
    def _add(self, message: Message) -> None:
        self._chat = self._chat.add(replace(message, at=self._context.clock().isoformat(timespec="seconds")))
        self._save()
        self.messagesChanged.emit()

    def _save(self) -> None:
        if self._context.store is None:
            return
        try:
            self._context.store.save(self._chat)
        except OSError:
            log.exception("Não foi possível salvar a conversa")
            self._notice = "Não foi possível salvar esta conversa no PC."

    def _say_self(self, text: str, private: bool = False) -> None:
        """Pluribus answers by itself (a command), on screen and aloud when the user spoke."""
        self._add(Message("system", text, author="Pluribus"))
        self._answer_aloud(text, private)
        self.stateChanged.emit()

    # ----- sending ------------------------------------------------------------------------------------
    @Slot(str, result=bool)
    def send(self, text: str) -> bool:
        """False = nothing was sent, keep the text in the field."""
        self._spoken_turn = False
        return self._receive(text)

    def _receive(self, text: str) -> bool:
        text = text.strip()
        if not text or self._request is not None:
            return False
        self._notice = ""
        if len(text) > MAX_MESSAGE_CHARS:
            self._notice = "A mensagem é longa demais. Envie como arquivo anexado."
            self.stateChanged.emit()
            return False
        if self._answers_proposal(text):
            return True
        name = self._context.name()
        if not clean(text, name):               # only called: "Pluribus?"
            self._warning = self._warned = ""
            self._add(Message("user", text))
            self._say_self("Estou aqui. Pode pedir.")
            return True
        command = parse(text, name)
        if self._attachments and command is not None and command.action not in (Action.NEW_DEMAND, Action.ASK_IA):
            command = None                      # the files are for an IA to read
        leaves = command is None or command.action in (Action.NEW_IMAGE, Action.ASK_IA)
        if not leaves:
            self._warning = self._warned = ""
            self._run(command, text)
            return True
        everything = text + as_material(self._attachments)
        findings = find_sensitive(everything)
        if findings and self._warned != everything:
            self._warned = everything
            kinds = ", ".join(dict.fromkeys(finding.kind.value for finding in findings))
            self._warning = f"A mensagem parece ter dados sensíveis ({kinds}). Envie de novo para confirmar."
            if self._spoken_turn:
                self._talking = False
            self.stateChanged.emit()
            return False
        self._warned = self._warning = ""
        names = [name for name, _ in self._attachments]
        shown = text + (f"\n\nAnexos: {', '.join(names)}" if names else "")
        self._add(Message("user", shown))
        self._tried = []
        if command is not None and command.action is Action.NEW_IMAGE:
            self._ask_image(command.argument)
        else:
            self._ask(as_material(self._attachments), command.argument if command is not None else "")
            self._attachments = []
        self.stateChanged.emit()
        return True

    # ----- "pode" -----
    def _pending(self) -> int | None:
        """The last thing said, when it is a proposal still open."""
        last = len(self._chat.messages) - 1
        return last if last >= 0 and self._chat.messages[last].proposal else None

    def _answers_proposal(self, text: str) -> bool:
        index, said = self._pending(), yes_or_no(text, self._context.name())
        if index is None or said is None:
            return False
        self._warning = self._warned = ""
        self._chat = self._chat.add(Message("user", text))
        self._carry_out(index, said)
        return True

    def _carry_out(self, index: int, accepted: bool) -> None:
        message = self._chat.messages[index]
        self._chat = self._chat.update(index, proposal="", proposal_text="")
        self._save()
        self.messagesChanged.emit()
        if not accepted:
            self._say_self("Tudo bem.")
        elif message.proposal == "criar_demanda":
            self._start_demand(message.proposal_text)
        elif message.proposal == "gerar_imagem":
            self._ask_image(message.proposal_text, chosen=True)
        elif self._context.demand().get("id") != message.proposal_text:
            self._say_self("Essa demanda não está mais aberta. Ela está no histórico de Demandas.")
        elif message.proposal == "ver_site":
            self._demand_action(Action.RUN_SITE)
        else:
            self._read_delivery()

    # ----- an image -----
    def _ask_image(self, text: str, chosen: bool = False) -> None:
        ai = self._context.ai
        platform_id = ai.drawer(text)
        other = "Muse" if "muse" in text.lower() else ""
        if platform_id is None:
            self._say_self("Quem gera imagens por aqui é o ChatGPT (pelo Codex) ou o Gemini (pelo Agy), e nenhum dos dois "
                           "foi encontrado neste PC.")
            return
        if chosen and find_sensitive(text):      # written by an IA: what the user typed was already checked
            self._say_self("A descrição proposta parece ter dados pessoais ou sensíveis, então não a enviei. "
                           "Descreva a imagem sem esses dados.")
            return
        if other and not chosen:
            self._add(Message("system", f"O {other} só gera imagens pelo app dele. Se quiser, o {self._name(platform_id)} gera esta agora.",
                              "Pluribus", proposal="gerar_imagem", proposal_text=text))
            self._answer_aloud(self._chat.messages[-1].text)
            self.stateChanged.emit()
            return
        self._draw(platform_id, text, ())

    def _draw(self, platform_id: str, text: str, tried: tuple[str, ...]) -> None:
        ai = self._context.ai
        self._png = None
        request = ai.draw(platform_id, f"Gere a imagem pedida entre <<< e >>>.\n<<<\n{text}\n>>>")
        if request is None:
            self._say_self(f"Não foi possível falar com o {self._name(platform_id)} agora.")
            return
        self._request, self._drawing = request, True
        self._feed = SentenceFeed()
        request.drawn.connect(lambda png: self._on_drawn(request, bytes(png)))
        request.done.connect(lambda _answer, problem: self._image_done(request, problem, text, (*tried, platform_id)))
        self.stateChanged.emit()

    def _on_drawn(self, request, png: bytes) -> None:
        if request is self._request:
            self._png = png

    def _image_done(self, request, problem: str, text: str, tried: tuple[str, ...]) -> None:
        if request is not self._request:
            return
        self._request, self._drawing = None, False
        png, self._png = self._png, None
        if problem or png is None:
            name = self._name(request.platform_id)
            other = next((pid for pid in self._context.ai.drawers() if pid not in tried), None)
            if other is not None:
                self._add(Message("system", f"{name} não conseguiu ({problem or 'nada veio'}). Pedi ao {self._name(other)}.",
                                  "Pluribus"))
                self._draw(other, text, tried)
                return
            self._say_self(f"Não consegui a imagem: {problem or f'{name} não entregou nada'}.")
            return
        name = self._context.save_image(png)
        if not name:
            self._say_self("A imagem ficou pronta, mas não foi possível gravá-la neste PC.")
            return
        text = "Aqui está a imagem. Se quiser mudar alguma coisa, é só dizer."
        self._add(Message("assistant", text, self._name(request.platform_id), image=name))
        self._answer_aloud(text)
        self.stateChanged.emit()

    # ----- the demand asked from here -----
    def follow_demand(self) -> None:
        """Called at every change of the demand on the screen."""
        if self._following:
            self._look.start()

    def _tell_demand(self) -> None:
        demand = self._context.demand()
        if not self._following:
            return
        if demand.get("id") != self._following:
            self._following = ""
            return
        if self._request is not None:           # an answer is on its way: this comes right after it
            self._look.start()
            return
        title = demand.get("demand", "")
        paused = demand.get("paused", "")
        if demand.get("finished"):
            self._following = ""
            site = demand.get("site")
            spent = demand.get("usage", "")
            text = f"O time terminou: “{title}”. {demand.get('status', '')} {spent}".rstrip() + " " + (
                "Quer ver o site rodando?" if site else "Quer que eu leia a entrega?")
            message = Message("system", text, "Pluribus", proposal="ver_site" if site else "ler_entrega",
                              proposal_text=demand["id"], optimize=demand["id"] if spent else "")
        elif demand.get("yourTurn") and paused != PAUSED_BY_USER:
            reason = paused or demand.get("status", "")
            if self._told == reason:
                return
            self._told = reason
            message = Message("system", f"Preciso de você na demanda “{title}”. {reason}", "Pluribus")
        else:
            return
        self._add(message)
        self._context.call_user(message.text)
        if self._follow_aloud and self._voice is not None and self._get_phase() == "idle":
            self._voice.say(for_speech(message.text))
        self.stateChanged.emit()

    # ----- the tokens of a demand -----
    @Slot(int)
    def optimize(self, index: int) -> None:
        """The "Como otimizar?" button of a finished demand."""
        message = self._message(index)
        if message is None or not message.optimize or self._request is not None:
            return
        self._chat = self._chat.update(index, optimize="").add(Message("user", "Como otimizar?"))
        self._spoken_turn = False
        self.messagesChanged.emit()
        if self._context.demand().get("id") != message.optimize:
            self._say_self("Essa demanda não está mais aberta. Abra-a no histórico de Demandas para analisar o gasto.")
        else:
            self._ask_advice()

    def _ask_advice(self) -> None:
        problem = self._context.demand_do(Action.OPTIMIZE) if self._context.demand().get("active") else "Não há nenhuma demanda aberta."
        self._wants_advice, self._advice_aloud = not problem, self._spoken_turn
        self._say_self(problem or "Perguntei ao CEO como gastar menos. A resposta aparece aqui.")

    def on_advice(self, text: str, problem: str) -> None:
        if not self._wants_advice:
            return
        if self._request is not None:            # it comes right after the answer in progress
            QTimer.singleShot(800, self, lambda: self.on_advice(text, problem))
            return
        self._wants_advice = False
        self._add(Message("system", problem, "Pluribus") if problem else Message("assistant", text, "CEO"))
        if self._advice_aloud and self._voice is not None and self._get_phase() == "idle":
            self._voice.say(for_speech(problem or text))
        self.stateChanged.emit()

    def _demand_action(self, action: Action) -> None:
        demand = self._context.demand()
        if not demand.get("active"):
            self._say_self("Não há nenhuma demanda aberta.")
            return
        self._say_self(self._context.demand_do(action))
        self.follow_demand()

    def _read_delivery(self) -> None:
        text = self._context.delivery()
        if not text:
            self._say_self("Ainda não há uma entrega pronta.")
            return
        if self._context.demand().get("site"):
            self._demand_action(Action.RUN_SITE)
            return
        self._add(Message("assistant", text, "Time"))
        self._answer_aloud(text)
        self.stateChanged.emit()

    def _choose(self) -> str | None:
        wanted = self._asked_for or self._context.saved_ia()
        if wanted != "auto":
            return wanted if wanted not in self._tried else None
        return self._context.ai.choose(self._chat.messages[-1].text, exclude=tuple(self._tried))

    def _ask(self, material: str = "", asked_for: str = "") -> None:
        """`asked_for`: the IA the user named in this message."""
        self._asked_for = asked_for
        if asked_for and self._context.ai.state(asked_for)[0] == "assisted":
            _, said = self._context.open_app(asked_for)
            self._say_self(f"O {self._name(asked_for)} só responde pelo app dele. {said}")
            return
        platform_id = self._choose()
        if platform_id is None:
            self._say_self("Nenhuma IA respondeu. Confira em Inteligências se elas estão instaladas e com login feito."
                           if self._tried else
                           "Não encontrei nenhuma IA de linha de comando neste PC. Instale o Claude Code, o Codex ou "
                           "o Antigravity CLI, ou crie uma demanda no modo assistido.")
            return
        question = self._chat.messages[-1].text
        # A short follow-up ("e o segundo?") is searched together with the previous question.
        previous = [m.text for m in self._chat.messages[:-1] if m.role == "user"][-1:]
        try:
            context = context_for(self._context.memory(), self._context.area_levels(),
                                  " ".join(previous + [question]) if len(question) < 60 else question,
                                  self._confirmed, ia=platform_id)
        except OSError:
            log.exception("Falha ao consultar o cérebro")
            context = BrainContext(())
        prompt = build_prompt(self._chat, self._name(platform_id), context, self._context.clock(),
                              self._situation(), material, self._spoken_turn,
                              images=self._context.ai.drawer() is not None, name=self._context.name())
        self._feed, self._spoke = SentenceFeed(), False
        # Talking: a fast model, and the first sentence is said while the rest is written.
        request = self._context.ai.ask(platform_id, prompt, live=True, quick=self._spoken_turn)
        if request is None:
            self._tried.append(platform_id)
            if self._context.saved_ia() == "auto" and not asked_for:
                self._ask(material)
            else:
                self._say_self(f"{self._name(platform_id)} não está disponível neste PC. "
                               "Escolha outra IA ou deixe no automático.")
            return
        self._request = request
        request.piece.connect(lambda piece: self._on_piece(request, piece))
        request.done.connect(lambda answer, problem: self._answered(request, context, material, answer, problem))
        self.stateChanged.emit()

    def _situation(self) -> str:
        demand = self._context.demand()
        if not demand.get("active"):
            return "nenhuma demanda aberta"
        return f"demanda \"{demand.get('demand', '')}\", fase {demand.get('phase', '')}. {demand.get('status', '')}"

    def _on_piece(self, request, piece: str) -> None:
        if request is not self._request:
            return
        self._say(self._feed.feed(piece))
        self.partialChanged.emit()

    def _say(self, sentences: list[str]) -> None:
        if self._voice is not None and self._spoken_turn and self._voice.streams:
            for sentence in sentences:
                self._voice.speak(sentence)
                self._spoke = True

    def _answered(self, request, context: BrainContext, material: str, answer: str, problem: str) -> None:
        if request is not self._request:
            return
        self._request = None
        self.partialChanged.emit()
        name = self._name(request.platform_id)
        if problem:
            if self._spoke:
                self._voice.cancel()        # half an answer was being said
            self._tried.append(request.platform_id)
            if self._context.saved_ia() == "auto" and not self._asked_for and self._choose() is not None:
                self._notice = f"{name} não respondeu. Perguntando a outra IA."
                self._ask(material)
                self.stateChanged.emit()
                return
            self._notice = ""
            self._say_self(f"{name} não conseguiu responder: {problem}")
            return
        text, proposal, proposal_text = parse_reply(answer)
        self._add(Message("assistant", text, name, context.files, context.needs_confirmation, proposal, proposal_text))
        if self._spoke or (self._voice is not None and self._spoken_turn and self._voice.streams):
            if not self._feed.shown:
                self._say(self._feed.feed(text))       # an IA that answers all at once
            self._say(self._feed.finish())
            if not self._voice.speak_end():
                self._listen_again()
        else:
            self._answer_aloud(text)
        self.stateChanged.emit()

    # ----- commands ---------------------------------------------------------------------------------------
    def _run(self, command: Command, text: str) -> None:
        action, argument = command.action, command.argument
        if action is Action.STOP:
            self.stop()
            return
        if action is Action.NEW_CHAT:
            self.newChat()
            return
        self._add(Message("user", text))
        now = self._context.clock()
        if action is Action.TIME:
            self._say_self(f"São {now:%H:%M}.")
        elif action is Action.DATE:
            self._say_self(f"Hoje é {_WEEKDAYS[now.weekday()]}, {now:%d/%m/%Y}.")
        elif action is Action.WHO:
            self._say_self(f"Eu sou {self._context.name()}, o seu assistente.")
        elif action is Action.HELP:
            self._say_self(HELP_TEXT)
        elif action is Action.OPEN_APP:
            _, message = self._context.open_app(argument)
            self._say_self(message)
        elif action is Action.OPEN_PAGE:
            self._say_self("Abrindo.")
            self._context.open_page(argument)
        elif action is Action.OPEN_DELIVERY:
            self._say_self("Abrindo." if self._context.demand().get("active") else "Não há nenhuma demanda aberta.")
            self._context.open_page("flow")
        elif action is Action.NEW_DEMAND:
            material, self._attachments = as_material(self._attachments), []
            self._start_demand(argument + material)
        elif action is Action.OPTIMIZE:
            self._ask_advice()
        elif action is Action.USAGE:
            self._say_self(self._context.demand().get("usage") or "Ainda não há gasto medido na demanda aberta."
                           if self._context.demand().get("active") else "Não há nenhuma demanda aberta.")
        elif action in (Action.DAY, Action.TEACH):
            self._say_self(self._context.day(action is Action.TEACH))
        elif action is Action.READ_DELIVERY:
            self._read_delivery()
        elif action in (Action.RUN_SITE, Action.KEEP_DELIVERY, Action.PAUSE_DEMAND, Action.RESUME_DEMAND, Action.SKIP_IMAGE):
            self._demand_action(action)
        elif action is Action.DEMAND_STATUS:
            demand = self._context.demand()
            steps = f", {demand['done']} de {demand['total']} etapas prontas" if demand.get("total") else ""
            self._say_self(f"{demand['phase']}{steps}. {demand.get('paused') or demand['status']}" if demand.get("active")
                           else "Não há nenhuma demanda aberta.")
        elif action is Action.KEEP:
            self.keepLast()
        elif action is Action.INBOX:
            names = self._context.inbox()
            self._say_self(f"Há {len(names)} {'item' if len(names) == 1 else 'itens'} na Inbox: "
                           + "; ".join(names[:6]) + ("; e outros." if len(names) > 6 else ".")
                           if names else "A Inbox está vazia.", private=True)
        elif action is Action.SEARCH:
            found = search_local(self._context.memory(), argument, 5) if self._context.memory().configured else ()
            self._say_self("Encontrei no cérebro:\n" + "\n".join(
                f"• {p.title}{' › ' + p.heading if p.heading else ''} ({p.path})\n  {' '.join(p.text.split())[:160]}…"
                for p in found) if found else f"Não encontrei nada sobre “{argument}” no cérebro.", private=True)

    def _start_demand(self, text: str) -> None:
        started, message = self._context.start_demand(text[:1].upper() + text[1:])
        demand = self._context.demand()
        if started and demand.get("auto"):
            self._following, self._follow_aloud, self._told = demand["id"], self._spoken_turn, ""
            message += " Eu aviso aqui quando terminar ou se precisar de você."
        self._say_self(message)
        self.follow_demand()

    # ----- actions on an answer -----------------------------------------------------------------------------
    def _message(self, index: int) -> Message | None:
        return self._chat.messages[index] if 0 <= index < len(self._chat.messages) else None

    @Slot(int)
    def keep(self, index: int) -> None:
        message = self._message(index)
        if message is not None and message.role == "assistant" and not message.kept:
            self._keeping = index
            self._context.keep(message.text, message.author)

    def keepLast(self) -> None:
        index = self._chat.last_answer()
        if index is None:
            self._say_self("Ainda não há uma resposta para salvar.")
        elif self._chat.messages[index].image:
            self._say_self("O cérebro guarda textos. Para guardar a imagem, use o botão Salvar imagem.")
        elif self._chat.messages[index].kept:
            self._say_self("A última resposta já está no cérebro.")
        else:
            self.keep(index)

    def on_kept(self, path: str, reason: str) -> None:
        """The brain writer finished a save asked from here."""
        if self._keeping is None:
            return
        index, self._keeping = self._keeping, None
        if self._message(index) is not None:
            self._chat = self._chat.update(index, kept=True)
            self._save()
            self.messagesChanged.emit()
        if self._spoken_turn:
            self._say_self(f"Salvei em {path}. {reason}", private=True)

    def on_keep_refused(self, message: str) -> None:
        if self._keeping is not None:
            self._keeping = None
            if self._spoken_turn:
                self._say_self(message, private=True)

    def on_undone(self) -> None:
        """The last save was undone: the button on the most recent saved answer works again."""
        saved = [i for i, message in enumerate(self._chat.messages) if message.kept]
        if not saved:
            return
        self._chat = self._chat.update(saved[-1], kept=False)
        self._save()
        self.messagesChanged.emit()

    @Slot(int)
    def acceptProposal(self, index: int) -> None:
        message = self._message(index)
        if message is None or not message.proposal:
            return
        if self._request is not None:
            return
        self._spoken_turn = False
        self._carry_out(index, True)

    @Slot(int)
    def copyImage(self, index: int) -> None:
        self._image_action(index, self._context.copy_image)

    @Slot(int)
    def saveImage(self, index: int) -> None:
        self._image_action(index, self._context.export_image)

    def _image_action(self, index: int, action: Callable[[str], str]) -> None:
        message = self._message(index)
        if message is not None and message.image:
            self._notice = action(message.image)
            self.stateChanged.emit()

    @Slot(int)
    def allowFiles(self, index: int) -> None:
        """The user lets the "Com confirmação" files of this answer go, and the question is asked again."""
        message = self._message(index)
        if message is None or self._request is not None or not message.waiting_files:
            return
        self._confirmed.update(message.waiting_files)
        question = next((m for m in reversed(self._chat.messages[:index]) if m.role == "user"), None)
        if question is None:
            return
        self._add(Message("user", question.text))
        self._tried = []
        self._ask()
        self.stateChanged.emit()

    @Slot(int)
    def copy(self, index: int) -> None:
        message = self._message(index)
        if message is not None:
            QGuiApplication.clipboard().setText(message.text)
            self._notice = "Copiado."
            self.stateChanged.emit()

    # ----- choices ----------------------------------------------------------------------------------------------
    @Slot(str)
    def chooseIa(self, platform_id: str) -> None:
        if platform_id == "auto" or self._context.ai.available(platform_id):
            self._context.save_ia(platform_id)
        else:
            self._notice = self._context.ai.state(platform_id)[1]
        self.stateChanged.emit()

    @Slot()
    def attach(self) -> None:
        self._notice = ""
        for path in self._context.choose_files():
            try:
                item = read_attachment(path)
            except (AttachmentError, OSError) as error:
                self._notice = str(error)
                continue
            self._attachments = [a for a in self._attachments if a[0] != item[0]] + [item]
        self.stateChanged.emit()

    @Slot(str)
    def detach(self, name: str) -> None:
        self._attachments = [item for item in self._attachments if item[0] != name]
        self.stateChanged.emit()

    @Slot()
    def newChat(self) -> None:
        self.stop()
        self._chat = Chat.new(self._context.clock())
        self._confirmed, self._attachments = set(), []
        self._notice = self._warning = self._warned = ""
        self._keeping = None
        self.messagesChanged.emit()
        self.historyChanged.emit()
        self.stateChanged.emit()

    @Slot(str)
    def openChat(self, chat_id: str) -> None:
        chat = self._context.store.load(chat_id) if self._context.store else None
        if chat is None:
            self._notice = "Não foi possível abrir esta conversa."
            self.stateChanged.emit()
            return
        self.newChat()
        self._chat = chat
        self.messagesChanged.emit()

    @Slot(str)
    def removeChat(self, chat_id: str) -> None:
        if self._context.store is not None:
            try:
                self._context.store.remove(chat_id)
            except OSError:
                self._notice = "Não foi possível tirar a conversa do histórico."
            if chat_id == self._chat.chat_id:
                self.newChat()
            self.historyChanged.emit()

    @Slot()
    def refreshHistory(self) -> None:
        self.historyChanged.emit()

    # ----- voice ---------------------------------------------------------------------------------------------------
    @Slot()
    def toggleVoice(self) -> None:
        """The one voice control: start talking, end the phrase, or stop the assistant."""
        if self._voice is None:
            return
        phase = self._get_phase()
        if phase == "hearing":
            self._voice.finish_phrase()
        elif phase in ("listening", "transcribing", "speaking", "thinking"):
            self.stop()
        elif phase == "idle":
            if self._voice.needs():
                self._asking_voice = True
                self.stateChanged.emit()
            else:
                self._begin_voice()

    @Slot()
    def acceptVoice(self) -> None:
        self._asking_voice = False
        self._begin_voice()

    @Slot()
    def declineVoice(self) -> None:
        self._asking_voice = False
        self.stateChanged.emit()

    def _begin_voice(self) -> None:
        self._notice = ""
        self._talking = True
        if self._voice.ready:
            self._voice.listen()
        else:
            self._listen_when_ready = True
            self._voice.prepare()
        self.stateChanged.emit()

    def _on_voice_state(self, state: str) -> None:
        if state == "ready" and self._listen_when_ready:
            self._listen_when_ready = False
            self._voice.listen()
        self.stateChanged.emit()

    def _on_level(self, level: float) -> None:
        self._level = level
        self.levelChanged.emit()

    def _on_phrase(self, text: str) -> None:
        self._spoken_turn = True
        if not self._receive(text) and self._warning == "":
            self._listen_again()

    def _on_silence(self) -> None:
        self._talking = False
        self.stateChanged.emit()

    def _on_spoken(self) -> None:
        if self._voice.times.get("ia") is not None:
            tempos.info("%s", self.timing)
        self._listen_again()

    @property
    def timing(self) -> str:
        """Where the time of the last spoken turn went, for Configurações and the log."""
        labels = (("pausa", "perceber que você terminou"), ("transcrever", "entender"),
                  ("ia", "resposta começar"), ("voz", "voz começar"))
        times = self._voice.times if self._voice is not None else {}
        return ", ".join(f"{label} {times[key]:.1f} s".replace(".", ",") for key, label in labels if key in times)

    def _on_voice_problem(self, message: str) -> None:
        self._talking = self._listen_when_ready = False
        self._notice = message
        self.stateChanged.emit()

    def _answer_aloud(self, text: str, private: bool = False) -> None:
        """`private`: it came from the brain on this PC without passing by any IA, so no voice service gets it."""
        if self._voice is None or not self._spoken_turn:
            return
        if not self._voice.say(for_speech(text), private):
            self._listen_again()

    def _listen_again(self) -> None:
        if self._talking and self._voice is not None and self._request is None:
            self._voice.listen()
        self.stateChanged.emit()

    @Slot()
    def stop(self) -> None:
        """Stop everything the assistant is doing: the IA, the microphone and the speech."""
        self._talking = self._listen_when_ready = False
        request, self._request = self._request, None
        self._drawing, self._png = False, None
        if request is not None:
            request.cancel()
            self._add(Message("system", "Você interrompeu a resposta.", author="Pluribus"))
        if self._voice is not None:
            self._voice.cancel()
        self.stateChanged.emit()

    def close(self) -> None:
        self._look.stop()
        request, self._request = self._request, None
        if request is not None:
            request.cancel()
        self._talking = False
        if self._voice is not None:
            self._voice.close()
