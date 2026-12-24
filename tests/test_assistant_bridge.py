"""1.0: the assistant end to end with fake IAs, microphone, transcription and speech."""
from datetime import datetime

from PySide6.QtCore import QObject, Signal

from pluribus.assistant.chat import ChatStore
from pluribus.desktop.assistant import AssistantBridge, AssistantContext
from pluribus.desktop.brain_writer import BrainWriter
from pluribus.desktop.voice import Voice, to_mono_16k
from pluribus.memory.keeper import BrainKeeper
from pluribus.orchestration.brain import AreaLevel
from tests.fakes_ai import FakeAi, app, pump
from tests.test_assistant_core import _tone
from tests.test_brain_keeper import _brain

NOW = datetime(2026, 12, 23, 10, 5)
NAMES = {"chatgpt": "ChatGPT", "gemini": "Gemini", "claude": "Claude", "muse": "Muse (Meta)"}


class FakeMic(QObject):
    data, failed = Signal(bytes), Signal(str)

    def __init__(self):
        super().__init__()
        self.open, self.works = False, True

    def start(self):
        self.open = self.works
        if not self.works:
            self.failed.emit("Nenhum microfone foi encontrado.")
        return self.works

    def stop(self):
        self.open = False


class FakeEar(QObject):
    heard, prepared = Signal(int, str, str), Signal(str)

    def __init__(self):
        super().__init__()
        self.has_package = self.has_model = True
        self.says = "Que horas são?"

    def installed(self):
        return self.has_package

    def downloaded(self):
        return self.has_model

    def prepare(self):
        self.has_model = True
        self.prepared.emit("")

    def transcribe(self, ticket, audio):
        self.last = ticket
        self.heard.emit(ticket, self.says, "")


class FakeMouth(QObject):
    finished = Signal()

    def __init__(self):
        super().__init__()
        self.said, self.problem = [], ""

    def say(self, text):
        self.said.append(text)
        return True

    def stop(self):
        pass


class FakeInstaller(QObject):
    finished = Signal(str)

    def start(self, package=""):
        self.started = True

    def stop(self):
        pass


class Bench:
    def __init__(self, tmp_path, answer=lambda command, prompt: f"resposta de {command}", **ai):
        self.ai = FakeAi(answer, **ai)
        self.memory = _brain(tmp_path / "cerebro")
        self.levels = {"03-Projetos": AreaLevel.FREE, "02-Trabalho": AreaLevel.CONFIRM}
        self.done, self.ia, self.files, self.demand = [], "auto", [], {"active": False}
        self.images, self.text = {}, ""
        self.mic, self.ear, self.mouth, self.installer = FakeMic(), FakeEar(), FakeMouth(), FakeInstaller()
        self.voice = Voice(self.mic, self.ear, self.mouth, self.installer)
        self.writer = BrainWriter(lambda: BrainKeeper(self.memory, tmp_path / "backups"), lambda: self.memory,
                                  lambda: self.levels, self.ai.service, lambda: NOW)
        self.store = ChatStore(tmp_path / "conversas")
        self.bridge = AssistantBridge(AssistantContext(
            memory=lambda: self.memory, area_levels=lambda: self.levels, names=lambda: NAMES, ai=self.ai.service,
            demand=lambda: self.demand, start_demand=lambda t: self.done.append(("demanda", t)) or (True, "Demanda iniciada."),
            open_app=lambda p: self.done.append(("app", p)) or (True, "App aberto."),
            open_page=lambda p: self.done.append(("tela", p)),
            keep=self.writer.keep, store=self.store,
            choose_files=lambda: self.files, clock=lambda: NOW, saved_ia=lambda: self.ia,
            save_ia=lambda p: setattr(self, "ia", p),
            demand_do=lambda action: self.done.append(action.value) or "Feito.", delivery=lambda: self.text,
            save_image=self.save_image, image_path=lambda name: f"/tmp/{name}" if name in self.images else "",
            call_user=lambda text: self.done.append(("chamou", text))), self.voice)
        self.writer.saved.connect(lambda path, reason, _id: self.bridge.on_kept(path, reason))
        self.writer.refused.connect(lambda message, _again: self.bridge.on_keep_refused(message))

    def save_image(self, png):
        name = f"imagem-{len(self.images) + 1}.png"
        self.images[name] = png
        return name

    def say(self, text):
        self.bridge.send(text)
        pump()

    @property
    def last(self):
        return self.bridge.messages[-1]


def test_question_goes_with_the_right_part_of_the_brain(tmp_path):
    b = Bench(tmp_path)
    b.say("Quantos posts no Blog eu faço por semana?")
    assert b.last["text"] == "resposta de claude" and b.last["author"] == "Pluribus · Claude"
    assert b.last["files"] == ["03-Projetos/blog.md"]
    prompt = b.ai.asked[0][1]
    assert "Dois posts por semana" in prompt and "Jogos e corrida" not in prompt


def test_files_that_need_confirmation_go_only_after_the_click(tmp_path):
    b = Bench(tmp_path)
    b.say("O que verificar no calendário e embalagens da cafeteria?")
    assert b.last["waiting"] == ["02-Trabalho/cardapio-sazonal.md"] and "Verificar fornecedores" not in b.ai.asked[0][1]
    b.bridge.allowFiles(b.last["index"])
    pump()
    assert "Verificar fornecedores" in b.ai.asked[1][1] and b.last["files"] == ["02-Trabalho/cardapio-sazonal.md"]


def test_commands_do_not_use_any_ia(tmp_path):
    b = Bench(tmp_path)
    for text in ("que horas são", "abra o Gemini", "crie uma demanda para escrever um post", "abrir configurações",
                 "procure corrida no cérebro", "ver a inbox"):
        b.say(text)
    texts = " | ".join(m["text"] for m in b.bridge.messages)
    assert "São 10:05." in texts and "04-Pessoal/interesses.md" in texts and "A Inbox está vazia." in texts
    assert b.done == [("app", "gemini"), ("demanda", "Escrever um post"), ("tela", "settings")]
    assert b.ai.asked == []


def test_automatic_choice_changes_ia_when_one_fails_but_a_direct_choice_does_not(tmp_path):
    def answer(command, prompt):
        if command == "claude":
            raise RuntimeError("limite atingido")
        return "ok de " + command
    b = Bench(tmp_path, answer)
    b.say("oi, tudo bem?")
    assert b.last["text"] == "ok de codex" and [c for c, _ in b.ai.asked] == ["claude", "codex"]
    b.bridge.chooseIa("claude")
    b.say("e agora?")
    assert "limite atingido" in b.last["text"] and b.last["role"] == "system"


def test_without_any_ia_it_says_so(tmp_path):
    b = Bench(tmp_path, installed=())
    b.say("me explique a fotossíntese")
    assert "Não encontrei nenhuma IA" in b.last["text"] and b.bridge.phase == "idle"


def test_sensitive_message_needs_to_be_sent_twice(tmp_path):
    b = Bench(tmp_path)
    assert b.bridge.send("O CPF é 529.982.247-25") is False
    assert b.ai.asked == [] and "CPF" in b.bridge.warning and b.bridge.messages == []
    assert b.bridge.send("O CPF é 529.982.247-25") is True


def test_keep_the_answer_in_the_brain_with_one_click(tmp_path):
    def answer(command, prompt):
        if "Organize um texto" in prompt:
            return '{"titulo": "Horta", "area": "Projetos", "arquivo": "", "pessoal": false}'
        return "Plante alface em março."
    b = Bench(tmp_path, answer)
    b.say("quando plantar alface?")
    b.bridge.keep(b.last["index"])
    pump()
    assert (b.memory.root / "03-Projetos/horta.md").read_text(encoding="utf-8").endswith("Plante alface em março.\n")
    assert b.last["kept"] is True


def test_proposal_becomes_a_demand_only_when_accepted(tmp_path):
    b = Bench(tmp_path, lambda c, p: 'Sugiro uma demanda.\n```json\n{"pluribus_acao": "criar_demanda", "texto": "fazer X"}\n```')
    b.say("me ajude com um projeto grande")
    assert b.last["proposal"] == "Criar esta demanda" and b.done == []
    b.bridge.acceptProposal(b.last["index"])
    assert b.done == [("demanda", "Fazer X")]
    assert not any(m["proposal"] for m in b.bridge.messages)


def test_stop_cancels_and_the_conversation_can_be_opened_again(tmp_path):
    b = Bench(tmp_path)
    b.ai.hold = True
    b.say("pergunta longa")
    assert b.bridge.phase == "thinking" and "Claude está pensando" in b.bridge.status
    assert b.bridge.send("outra") is False
    b.bridge.stop()
    assert b.bridge.phase == "idle" and b.ai.stopped == 1
    first = b.bridge.chat
    b.bridge.newChat()
    assert b.bridge.messages == [] and b.bridge.history[0]["title"] == "pergunta longa"
    b.bridge.openChat(first.chat_id)
    assert b.bridge.chat == first


PROPOSAL = '%s\n```json\n{"pluribus_acao": "%s", "texto": "%s"}\n```'


def test_a_word_accepts_or_refuses_what_was_proposed(tmp_path):
    b = Bench(tmp_path, lambda c, p: PROPOSAL % ("Sugiro o time.", "criar_demanda", "fazer X"))
    b.say("me ajude com um projeto grande")
    b.say("agora não")
    assert b.done == [] and b.last["text"] == "Tudo bem." and not any(m["proposal"] for m in b.bridge.messages)
    b.say("pode")                                       # nothing is open any more: it is a message like any other
    assert b.done == [] and len(b.ai.asked) == 2 and b.last["proposal"]
    b.say("pode sim")
    assert b.done == [("demanda", "Fazer X")] and len(b.ai.asked) == 2


def test_an_image_is_asked_shown_and_changed(tmp_path):
    def answer(command, prompt):
        if "ferramenta de gerar imagens" in prompt:
            return b"\x89PNG" + prompt.encode()
        return PROPOSAL % ("Clareio o céu.", "gerar_imagem", "cafeteria com céu claro")
    b = Bench(tmp_path, answer)
    b.ai.hold = True
    b.say("Pluribus, gere uma imagem de uma cafeteria")
    assert "gerando a imagem" in b.bridge.status and b.ai.runners[-1].draws
    b.ai.hold = False
    b.ai.turns[-1].finish()
    assert b.last["image"].endswith("imagem-1.png") and b.last["author"] == "Pluribus · ChatGPT" and not b.last["imageLost"]
    b.say("deixe o céu mais claro")
    assert "gerar_imagem: o ChatGPT ou o Gemini gera" in b.ai.asked[-1][1] and b.last["proposal"] == "Gerar a imagem"
    b.say("pode")
    assert b.last["image"].endswith("imagem-2.png") and "cafeteria com céu claro" in b.ai.asked[-1][1]
    saved = b.store.load(b.bridge.chat.chat_id)
    assert saved == b.bridge.chat and saved.messages[-1].image == "imagem-2.png"
    b.images.clear()
    assert b.last["image"] == "" and b.last["imageLost"]
    b.say("salve isso no cérebro")
    assert "Salvar imagem" in b.last["text"]


def test_images_that_cannot_be_made_are_told(tmp_path):
    def refuse(command, prompt):
        raise RuntimeError("limite do plano")
    b = Bench(tmp_path, refuse)
    b.say("gere uma imagem de trigo no Muse")
    assert b.ai.asked == [] and "pelo app dele" in b.last["text"] and b.last["proposal"]
    b.say("pode")
    assert "limite do plano" in b.last["text"] and b.bridge.phase == "idle"
    assert [command for command, _ in b.ai.asked] == ["codex", "agy"]           # each one tried once
    b.ai.asked.clear()
    b.say("gere uma imagem de trigo no Gemini")
    assert [command for command, _ in b.ai.asked] == ["agy", "codex"]           # the one that was named comes first
    del b.ai.asked[1:]
    assert b.bridge.send("gere uma imagem com o CPF 529.982.247-25") is False and len(b.ai.asked) == 1
    b.bridge.newChat()
    b.ai.answer = lambda c, p: PROPOSAL % ("Faço.", "gerar_imagem", "cartaz com CPF 529.982.247-25")
    b.say("quero um cartaz")
    b.say("sim")
    assert "não a enviei" in b.last["text"] and len(b.ai.asked) == 2
    alone = Bench(tmp_path / "b", installed=("claude",))
    alone.say("gere uma imagem de trigo")
    assert "nenhum dos dois" in alone.last["text"] and alone.ai.asked == []


def test_asking_one_ia_by_name(tmp_path):
    b = Bench(tmp_path)
    b.say("pergunte ao Gemini se vai chover")
    assert [c for c, _ in b.ai.asked] == ["agy"] and b.last["author"] == "Pluribus · Gemini"
    b.say("e amanhã?")
    assert b.ai.asked[-1][0] == "claude" and b.ia == "auto"             # only for that question
    b.say("pergunte ao Muse se vai chover")
    assert b.done == [("app", "muse")] and "só responde pelo app" in b.last["text"] and len(b.ai.asked) == 2


def _demand(**more):
    return {"active": True, "id": "d1", "auto": True, "paused": "", "site": False, "finished": False, "yourTurn": False,
            "demand": "site da loja", "phase": "Execução", "status": "Claude está trabalhando.", "done": 1, "total": 2, **more}


def test_the_demand_asked_here_is_told_here(tmp_path):
    b = Bench(tmp_path)
    b.demand = _demand()
    b.say("crie um site para uma loja")
    assert b.done == [("demanda", "Crie um site para uma loja")] and "Eu aviso" in b.last["text"]
    b.say("como está a demanda?")
    assert "1 de 2 etapas" in b.last["text"]
    said = len(b.bridge.messages)
    b.bridge._tell_demand()
    assert len(b.bridge.messages) == said                              # still working: nothing to say
    b.demand = _demand(yourTurn=True, status="Sua vez: levar o pedido.")
    for _ in range(3):
        b.bridge._tell_demand()
    assert len(b.bridge.messages) == said + 1 and "Preciso de você" in b.last["text"]       # once
    b.say("pause a demanda")
    b.demand = _demand(yourTurn=True, paused="Você pausou a execução.")
    b.bridge._tell_demand()
    assert "pausar_demanda" in b.done and b.last["text"] == "Feito."
    b.demand = _demand(finished=True, yourTurn=True, site=True, status="Entrega pronta para você conferir.")
    b.bridge._tell_demand()
    assert "O time terminou" in b.last["text"] and b.last["proposal"] == "Ver rodando" and b.done[-1][0] == "chamou"
    b.bridge._tell_demand()
    assert "O time terminou" in b.last["text"]
    b.say("quero")
    assert b.done[-1] == "ver_site"


def test_the_delivery_is_read_and_another_demand_is_not_confused_with_it(tmp_path):
    b = Bench(tmp_path)
    b.demand, b.text = _demand(), "Post pronto."
    b.say("crie uma demanda para um post")
    b.demand = _demand(finished=True)
    b.bridge._tell_demand()
    assert b.last["proposal"] == "Ler a entrega"
    b.say("sim")
    assert b.last["text"] == "Post pronto." and b.last["author"] == "Time"
    b.say("leia a entrega")
    assert b.last["text"] == "Post pronto."
    b.demand = _demand()
    b.say("crie uma demanda para outro post")
    b.demand = _demand(finished=True)
    b.bridge._tell_demand()
    b.demand = _demand(id="d2")
    b.say("sim")
    assert "histórico" in b.last["text"]


def test_news_waits_for_the_answer_in_progress(tmp_path):
    b = Bench(tmp_path)
    b.demand = _demand()
    b.say("crie um site para uma loja")
    b.ai.hold = True
    b.say("enquanto isso, me conte uma curiosidade")
    b.demand = _demand(finished=True)
    b.bridge._tell_demand()
    assert "O time terminou" not in b.last["text"]
    b.ai.turns[-1].finish()
    b.bridge._tell_demand()
    assert "O time terminou" in b.last["text"]


# ----- voice -----------------------------------------------------------------------------------------

def _speak(b):
    b.mic.data.emit(_tone(600, 100))
    b.mic.data.emit(_tone(900, 8000))
    assert b.bridge.phase == "hearing" and b.bridge.level > 0
    b.mic.data.emit(_tone(1300, 100))
    pump()


def test_voice_conversation_listens_answers_and_listens_again(tmp_path):
    b = Bench(tmp_path)
    b.bridge.toggleVoice()
    pump()
    assert b.bridge.phase == "listening" and b.mic.open and b.bridge.talking
    _speak(b)
    assert b.mouth.said == ["São 10:05."] and b.bridge.phase == "speaking" and not b.mic.open   # never hears itself
    b.mouth.finished.emit()
    assert b.bridge.phase == "listening" and b.mic.open
    b.ear.says = "Explique a fotossíntese"
    _speak(b)
    assert b.mouth.said[-1] == "resposta de claude" and "voz alta" in b.ai.asked[0][1]
    b.mouth.finished.emit()
    b.ear.says = "obrigado"
    _speak(b)
    assert b.bridge.phase == "idle" and not b.mic.open and not b.bridge.talking


def test_a_demand_asked_aloud_is_told_and_accepted_aloud(tmp_path):
    b = Bench(tmp_path)
    b.demand, b.text = _demand(), "Post pronto."
    b.ear.says = "Pluribus, crie uma demanda para um post."
    b.bridge.toggleVoice()
    _speak(b)
    b.bridge.stop()                                     # the user went to do something else
    b.demand = _demand(finished=True)
    b.bridge._tell_demand()
    assert "O time terminou" in b.mouth.said[-1] and not b.mic.open      # told aloud, and the microphone stays closed
    b.mouth.finished.emit()
    b.ear.says = "Pode."
    b.bridge.toggleVoice()
    _speak(b)
    assert b.mouth.said[-1] == "Post pronto."


def test_silence_closes_the_microphone(tmp_path):
    b = Bench(tmp_path)
    b.bridge.toggleVoice()
    b.mic.data.emit(_tone(10_000, 50))
    assert not b.mic.open and b.bridge.phase == "idle" and not b.bridge.talking


def test_first_use_asks_before_installing_anything(tmp_path):
    b = Bench(tmp_path)
    b.ear.has_package = b.ear.has_model = False
    b.bridge.toggleVoice()
    assert b.bridge.askingVoice and not hasattr(b.installer, "started") and not b.mic.open
    b.bridge.declineVoice()
    assert not b.bridge.askingVoice
    b.bridge.toggleVoice()
    b.bridge.acceptVoice()
    assert b.installer.started and b.bridge.phase == "preparing"
    b.ear.has_package = True
    b.installer.finished.emit("")
    assert b.bridge.phase == "listening"


def test_problems_with_microphone_or_install_are_shown_and_never_stick(tmp_path):
    b = Bench(tmp_path)
    b.mic.works = False
    b.bridge.toggleVoice()
    assert "microfone" in b.bridge.notice and b.bridge.phase == "idle" and not b.bridge.talking
    b.ear.has_package = False
    b.voice._ready = False
    b.bridge.toggleVoice()
    b.bridge.acceptVoice()
    b.installer.finished.emit("Sem internet.")
    assert b.bridge.notice == "Sem internet." and b.bridge.phase == "idle"


def test_a_late_transcription_after_stopping_is_ignored(tmp_path):
    b = Bench(tmp_path)
    b.ear.transcribe = lambda ticket, audio: setattr(b.ear, "last", ticket)
    b.bridge.toggleVoice()
    _speak(b)
    assert b.bridge.phase == "transcribing"
    b.bridge.toggleVoice()
    b.ear.heard.emit(b.ear.last, "tarde demais", "")
    assert b.bridge.messages == [] and b.bridge.phase == "idle"


def test_other_microphone_formats_are_converted():
    import numpy as np
    app()
    stereo = np.zeros((48_000, 2), dtype="float32")
    stereo[:] = 0.5
    out = np.frombuffer(to_mono_16k(stereo.tobytes(), 48_000, 2, "float32"), dtype="int16")
    assert len(out) == 16_000 and abs(int(out[100]) - 16383) < 3
