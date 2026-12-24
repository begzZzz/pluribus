"""1.0: speaking while the answer is written, neural voices, and the live output of Claude Code."""
import hashlib
import json
import sys
import tarfile

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtTest import QTest

import pluribus.desktop.neural_voice as nv
from pluribus.assistant.speech import MORE, SentenceFeed
from pluribus.desktop import conversations as conv
from pluribus.settings import VOICES
from tests.fakes_ai import app, pump
from tests.test_assistant_bridge import Bench, _speak


def test_sentences_come_out_as_soon_as_they_end():
    feed, said = SentenceFeed(), []
    for piece in ("Oi. Você tem ", "dois itens na Inbox. O Dr. Silva pe", "diu 3.500 mudas", " hoje! E", " mais"):
        said.append(feed.feed(piece))
    assert said == [[], ["Oi. Você tem dois itens na Inbox."], [], ["O Dr. Silva pediu 3.500 mudas hoje!"], []]
    assert feed.finish() == ["E mais"] and feed.finish() == []


def test_code_proposals_and_long_answers_are_not_read():
    feed = SentenceFeed()
    said = feed.feed('Sugiro uma demanda para isso.\n```json\n{"pluribus_acao": "criar_demanda", "texto": "Fale isto. E isto."}\n```')
    assert said + feed.finish() == ["Sugiro uma demanda para isso."]
    assert feed.shown == "Sugiro uma demanda para isso."
    long = SentenceFeed()
    said = long.feed("Esta frase tem um tamanho comum e repete. " * 60) + long.finish()
    assert said[-1] == MORE and said.count(MORE) == 1 and sum(map(len, said)) < 1000


# ----- the live output of the program ---------------------------------------------------------------

def _event(text):
    return json.dumps({"type": "stream_event", "event": {"type": "content_block_delta",
                                                         "delta": {"type": "text_delta", "text": text}}}, ensure_ascii=False)


def _run(tmp_path, lines, code=0, stderr=""):
    script = tmp_path / "claude.py"
    script.write_text("import sys\nsys.stdin.read()\n" + "".join(
        f"sys.stdout.buffer.write({(line + chr(10)).encode('utf-8')!r}); sys.stdout.flush()\n" for line in lines)
        + f"sys.stderr.write({stderr!r})\nsys.exit({code})\n", encoding="utf-8")
    app()
    runner = conv.Runner("claude", "Claude", (str(script),), live=True)
    turn = conv.TurnProcess(runner, sys.executable, "oi")
    pieces, done = [], []
    turn.piece.connect(pieces.append)
    turn.done.connect(lambda *result: done.append(result))
    turn.start()
    for _ in range(200):
        if done:
            break
        QTest.qWait(20)
    return pieces, done


def test_claude_live_gives_pieces_and_the_result(tmp_path):
    result = json.dumps({"type": "result", "is_error": False, "result": "Olá, coração."}, ensure_ascii=False)
    pieces, done = _run(tmp_path, [json.dumps({"type": "system"}), _event("Olá, "), _event("coração."), result])
    assert pieces == ["Olá, ", "coração."] and done == [("Olá, coração.", "")]


def test_claude_live_errors_are_reported(tmp_path):
    result = json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": "Not signed in"})
    assert "Not signed in" in _run(tmp_path, [result], code=1)[1][0][1]
    assert _run(tmp_path, [json.dumps({"type": "system"})])[1][0][0] == ""


def test_talking_asks_the_fast_model_and_typing_the_usual_one(tmp_path):
    b = Bench(tmp_path)
    b.say("oi, tudo bem?")
    b.ear.says = "explique a fotossíntese"
    b.bridge.toggleVoice()
    _speak(b)
    typed, spoken = b.ai.runners
    assert typed.live and "--model" not in typed.arguments
    assert spoken.live and spoken.arguments[-4:] == ("--model", "sonnet", "--effort", "low")
    for runner in (typed, spoken):           # the tools stay off in both
        assert runner.arguments[runner.arguments.index("--tools") + 1] == "" and "--safe-mode" in runner.arguments


def test_an_old_claude_without_the_live_options_still_answers(tmp_path):
    b = Bench(tmp_path)

    def answer(command, prompt):
        if b.ai.runners[-1].live:
            raise RuntimeError("Claude terminou com erro. error: unknown option '--effort'")
        return "respondi do jeito antigo"
    b.ai.answer = answer
    b.say("oi, tudo bem?")
    assert b.last["text"] == "respondi do jeito antigo"
    b.say("e agora?")
    assert not b.ai.runners[-1].live and len(b.ai.runners) == 3      # learned: does not try again


# ----- speaking in pieces -----------------------------------------------------------------------------

class FakeSpeaker(QObject):
    finished, started = Signal(), Signal()

    def __init__(self):
        super().__init__()
        self.played, self.closed, self.rate = [], False, 0

    def open(self, rate):
        self.rate, self.closed = rate, False
        return ""

    def add(self, pcm):
        if not self.played:
            self.started.emit()
        self.played.append(pcm)

    def close_queue(self):
        self.closed = True

    def stop(self):
        self.played = []


class FakeEngine:
    rate = 22_050

    def __init__(self):
        self.texts = []

    def create(self, text, speed):
        import numpy as np
        self.texts.append(text)
        return np.full(100, 0.1, dtype="float32")


def _neural(b, tmp_path, monkeypatch):
    engine, speaker = FakeEngine(), FakeSpeaker()
    monkeypatch.setattr(nv, "engine_installed", lambda: True)
    monkeypatch.setattr(nv, "voice_ready", lambda voice, folder: True)
    mouth = nv.NeuralMouth(nv.VOICES[0], 1.0, lambda: tmp_path, speaker, lambda voice, folder: engine)
    b.voice.use_neural(mouth)
    _wait(lambda: b.voice.neural_ready)
    return engine, speaker


def _wait(condition):
    for _ in range(300):
        if condition():
            return
        QTest.qWait(10)
    raise AssertionError("não aconteceu")


def test_the_first_sentence_is_said_before_the_answer_ends(tmp_path, monkeypatch):
    b = Bench(tmp_path)
    engine, speaker = _neural(b, tmp_path, monkeypatch)
    b.ai.hold, b.ear.says = True, "explique a fotossíntese"
    b.bridge.toggleVoice()
    _speak(b)
    turn = b.ai.turns[-1]
    turn.piece.emit("As plantas usam a luz do sol. Com ela")
    _wait(lambda: speaker.played)
    assert b.bridge.phase == "speaking" and b.bridge.working and not b.mic.open
    assert "As plantas usam" in b.bridge.partial
    turn.piece.emit(", fazem açúcar.")
    b.ai.answer = lambda command, prompt: "As plantas usam a luz do sol. Com ela, fazem açúcar."
    turn.finish()
    _wait(lambda: speaker.closed)
    assert engine.texts[1:] == ["As plantas usam a luz do sol.", "Com ela, fazem açúcar."]
    assert b.last["text"].endswith("açúcar.") and b.bridge.partial == ""
    speaker.finished.emit()
    assert b.bridge.phase == "listening" and b.mic.open
    assert "entender" in b.bridge.timing and "voz começar" in b.bridge.timing


def test_an_ia_that_answers_all_at_once_uses_the_same_voice(tmp_path, monkeypatch):
    b = Bench(tmp_path, lambda c, p: "Primeira frase completa. Segunda frase completa.", installed=("agy",))
    engine, speaker = _neural(b, tmp_path, monkeypatch)
    b.ear.says = "explique a fotossíntese"
    b.bridge.toggleVoice()
    _speak(b)
    _wait(lambda: speaker.closed)
    assert engine.texts[1:] == ["Primeira frase completa.", "Segunda frase completa."] and b.mouth.said == []
    b.bridge.toggleVoice()          # interrupted
    assert b.bridge.phase == "idle" and speaker.played == []


def test_stop_in_the_middle_silences_and_late_sentences_are_dropped(tmp_path, monkeypatch):
    b = Bench(tmp_path)
    engine, speaker = _neural(b, tmp_path, monkeypatch)
    b.ai.hold, b.ear.says = True, "explique a fotossíntese"
    b.bridge.toggleVoice()
    _speak(b)
    turn = b.ai.turns[-1]
    turn.piece.emit("Uma frase inteira aqui. ")
    _wait(lambda: speaker.played)
    b.bridge.stop()
    turn.piece.emit("Outra frase inteira aqui. ")
    QTest.qWait(80)
    assert speaker.played == [] and b.bridge.phase == "idle" and len(engine.texts) == 2


def test_windows_voice_is_used_until_the_neural_one_is_ready(tmp_path, monkeypatch):
    b = Bench(tmp_path)
    monkeypatch.setattr(nv, "voice_ready", lambda voice, folder: False)
    states = []
    b.voice.voiceChanged.connect(lambda state, detail: states.append((state, detail)))
    b.voice.use_neural(nv.NeuralMouth(nv.VOICES[3], 1.0, lambda: tmp_path, FakeSpeaker()))
    assert states == []                      # nothing is downloaded without the user asking
    b.bridge.toggleVoice()
    _speak(b)
    assert b.mouth.said == ["São 10:05."]
    b.voice.cancel()
    import pluribus.desktop.voice as voice
    monkeypatch.setattr(voice, "engine_installed", lambda: False)
    b.voice.use_neural(nv.NeuralMouth(nv.VOICES[3], 1.0, lambda: tmp_path, FakeSpeaker()), download=True)
    b.installer.finished.emit("Sem internet.")
    assert states == [("preparing", ""), ("failed", "Sem internet.")]


# ----- the voices ------------------------------------------------------------------------------------------

def test_catalog_and_settings_agree():
    assert VOICES == ("windows", *nv.VOICE_KEYS, "elevenlabs")


def test_what_is_read_in_portuguese():
    assert nv.readable("São 6:10 e 9:00, R$ 1.250,00 e 5%") == "São 6 e 10 e 9 horas, 1250 reais e 5 por cento"


def test_a_download_that_does_not_match_is_thrown_away(tmp_path, monkeypatch):
    package = tmp_path / "origem.tar.bz2"
    folder = tmp_path / "v"
    (tmp_path / "pt_BR-faber-medium.onnx").write_bytes(b"modelo")
    (tmp_path / "pt_BR-faber-medium.onnx.json").write_bytes(b"{}")
    with tarfile.open(package, "w:bz2") as archive:
        for name in ("pt_BR-faber-medium.onnx", "pt_BR-faber-medium.onnx.json"):
            archive.add(tmp_path / name, "../../fora/" + name)      # paths inside are never followed
    monkeypatch.setattr(nv, "_PIPER", package.as_uri() + "#{0}")
    voice = nv.voice_by_key("faber")
    with pytest.raises(ValueError):
        nv.download_voice(voice, folder)
    assert not nv.voice_ready(voice, folder) and list((folder / "piper").iterdir()) == []
    from dataclasses import replace
    good = replace(voice, sha256=hashlib.sha256(package.read_bytes()).hexdigest())
    nv.download_voice(good, folder)
    assert nv.voice_ready(good, folder) and (folder / "piper/faber.onnx").read_bytes() == b"modelo"
    assert sorted(p.name for p in (folder / "piper").iterdir()) == ["faber.onnx", "faber.onnx.json"]


def test_loudness_is_evened_out():
    import numpy as np
    loud = np.frombuffer(nv.to_pcm(np.array([0.1, -0.05], "float32")), "int16")
    padded = nv.to_pcm(np.concatenate([np.zeros(9000), np.full(4000, 0.1), np.zeros(9000)]), 22_050)
    assert 4000 < len(padded) // 2 < 7000              # the silence around is gone, the sentence is whole
    assert abs(int(loud[0]) - 24575) < 3 and nv.to_pcm(np.array([], "float32")) == b""


def test_choosing_a_voice_in_the_settings(tmp_path, monkeypatch):
    from tests.test_window_v1 import Bench as Window
    b = Window(tmp_path)
    w = b.window
    used = []
    w.voice.use_neural = lambda mouth, download=False: used.append((mouth and mouth.voice.key, download))
    w.show_page("settings")
    w.voice_combo.setCurrentIndex(w.voice_combo.findData("cadu"))
    w.voice_combo.activated.emit(w.voice_combo.currentIndex())
    assert used == [("cadu", True)] and b.store.load().settings.voice == "cadu"
    assert "Ouvir" in w.voice_status.text()
    w.close()
    pump()


def test_the_speaker_with_the_real_qt_states(monkeypatch):
    """Like the microphone: the states must be the ones the real QAudioSink returns."""
    from PySide6 import QtMultimedia
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtMultimedia import QAudioSink, QtAudio
    app()
    assert all(hasattr(QAudioSink, name) for name in ("bytesFree", "setBufferSize", "state", "start", "stop"))

    class Sink(QObject):
        def __init__(self, device, audio_format, parent):
            super().__init__(parent)
            self.now = QtAudio.State.ActiveState

        def setBufferSize(self, size):
            self.size = size

        def start(self):
            self.io = QBuffer(self)
            self.io.open(QIODevice.OpenModeFlag.WriteOnly)
            return self.io

        def bytesFree(self):
            return 1000

        def state(self):
            return self.now

        def stop(self):
            pass

    class Device:
        def isNull(self):
            return False
    monkeypatch.setattr(QtMultimedia, "QAudioSink", Sink)
    monkeypatch.setattr(QtMultimedia.QMediaDevices, "defaultAudioOutput", staticmethod(lambda: Device()))
    speaker, events = nv.Speaker(), []
    speaker.started.connect(lambda: events.append("som"))
    speaker.finished.connect(lambda: events.append("fim"))
    assert speaker.open(22_050) == ""
    speaker.add(b"\1\0" * 1200)
    for _ in range(5):
        speaker._pump()
    speaker.close_queue()
    speaker._pump()
    assert events == ["som"]                 # still sounding
    sink = speaker._sink
    assert sink.io.data().size() == 2400
    sink.now = QtAudio.State.IdleState
    speaker._pump()
    assert events == ["som", "fim"]


def test_many_clicks_download_the_voice_only_once(tmp_path, monkeypatch):
    """On the user's Windows each click started another download, and they blocked each other's files."""
    import threading
    import time
    voice, running, seen = nv.voice_by_key("faber"), [], []

    def slow(chosen, folder):
        running.append(1)
        seen.append(len(running))
        time.sleep(0.05)
        for path in nv.voice_files(chosen, folder):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x")
        running.pop()
    monkeypatch.setattr(nv, "_download", slow)
    threads = [threading.Thread(target=nv.download_voice, args=(voice, tmp_path)) for _ in range(5)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert seen == [1] and nv.voice_ready(voice, tmp_path)


def test_a_file_held_by_the_antivirus_is_tried_again(tmp_path, monkeypatch):
    real, calls = nv.os.replace, []

    def held(source, target):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError(5, "Acesso negado")
        real(source, target)
    monkeypatch.setattr(nv.os, "replace", held)
    (tmp_path / "a").write_bytes(b"1")
    nv._replace(tmp_path / "a", tmp_path / "b", wait=0)
    assert len(calls) == 3 and (tmp_path / "b").read_bytes() == b"1"

    def unlink(self, missing_ok=False):
        raise PermissionError(32, "em uso")
    monkeypatch.setattr(nv.Path, "unlink", unlink)
    nv._discard(tmp_path / "b")                  # never hides the real problem


def test_clicking_again_while_the_voice_downloads_changes_nothing(tmp_path, monkeypatch):
    from pluribus.desktop import app as desktop
    from tests.test_window_v1 import Bench as Window
    b = Window(tmp_path)
    prepared = []
    monkeypatch.setattr(nv.NeuralMouth, "ready", property(lambda self: False))
    monkeypatch.setattr(nv.NeuralMouth, "prepare", lambda self: prepared.append(self))
    monkeypatch.setattr("pluribus.desktop.voice.engine_installed", lambda: True)
    monkeypatch.setattr(desktop, "models_folder", lambda: tmp_path / "modelos")
    w = b.window
    w.voice_combo.setCurrentIndex(w.voice_combo.findData("faber"))
    w._choose_voice()
    assert w.voice_status.text().startswith("Baixando")       # and not "Clique em Ouvir" again
    w._hear_voice()
    w.speed_combo.setCurrentIndex(w.speed_combo.findData(1.15))
    w._choose_voice()
    w._hear_voice()
    assert len(prepared) == 1 and w.voice_status.text().startswith("Baixando")
    assert w.voice.neural.speed == 1.15
    w.voice.neural.prepared.emit("Falhou.")
    assert w.voice_status.text().startswith("Falhou.")
    w._hear_voice()                                           # after a failure it does try again
    assert len(prepared) == 2
    w.close()
    pump()
