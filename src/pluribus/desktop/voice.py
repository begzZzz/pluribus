"""Voice (1.0): microphone, transcription and speech, all on this PC.

- Listening uses Qt's own microphone access and the rules in `assistant.listening`.
- Transcription is faster-whisper (Whisper on the CPU). It is an optional part: the user
  installs it with one click, and the model is downloaded once. After that, no audio and no
  text leaves the PC for this.
- Speech uses a neural voice the user chose (`neural_voice`), sentence by sentence, or the voices
  installed in Windows, through Qt.

The microphone is open only while the screen says so: from the moment the user asks until the
phrase ends. It is closed while Pluribus thinks and speaks, so it never hears itself.
"""

from __future__ import annotations

import hashlib
import importlib.util
import logging
import os
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from pluribus.desktop.neural_voice import PACKAGE as NEURAL_PACKAGE
from pluribus.desktop.neural_voice import NeuralMouth, engine_installed
from pluribus.files import swap
from pluribus.assistant.listening import PAUSE_MS, SAMPLE_RATE, Heard, SpeechDetector

log = logging.getLogger(__name__)
MODEL = "small"                       # good Portuguese on an ordinary CPU
MODEL_NOTE = "cerca de 500 MB"
MODEL_REVISION = "536b0662742c02347bc0e980a01041f333bce120"      # of Systran/faster-whisper-small, with the SHA-256 of each file
MODEL_FILES = {
    "config.json": "b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828",
    "model.bin": "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671",
    "tokenizer.json": "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab",
    "vocabulary.txt": "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913",
}
PACKAGE = "voz-ouvir.txt"             # faster-whisper and what it needs: exact versions, each file checked by SHA-256
HINT = "Pluribus, ChatGPT, Gemini, Claude, Muse, cérebro, demanda, Inbox."


def models_folder() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    return (Path(base) / "Pluribus" if base else Path.home() / ".pluribus") / "modelos"


def to_mono_16k(data: bytes, rate: int, channels: int, kind: str) -> bytes:
    """Microphones that refuse 16 kHz mono: convert what they give ("int16", "int32", "float32")."""
    import numpy as np
    scale = {"int16": 1.0, "int32": 1 / 65536, "float32": 32767.0}[kind]
    samples = np.frombuffer(data, dtype=kind).astype(np.float32) * scale
    samples = samples[: len(samples) // channels * channels].reshape(-1, channels).mean(axis=1)
    if rate != SAMPLE_RATE and len(samples):
        size = max(int(len(samples) * SAMPLE_RATE / rate), 1)
        samples = np.interp(np.linspace(0, len(samples) - 1, size), np.arange(len(samples)), samples)
    return np.clip(samples, -32768, 32767).astype(np.int16).tobytes()


class Microphone(QObject):
    """Gives 16 kHz mono 16-bit audio in pieces."""
    data = Signal(bytes)
    failed = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._source = self._device = self._format = None

    def start(self) -> bool:
        from PySide6.QtMultimedia import QAudioFormat, QMediaDevices
        self.stop()
        default = QMediaDevices.defaultAudioInput()
        if default.isNull():
            self.failed.emit("Nenhum microfone foi encontrado. Conecte um e tente de novo.")
            return False
        wanted = QAudioFormat()
        wanted.setSampleRate(SAMPLE_RATE)
        wanted.setChannelCount(1)
        wanted.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        # Some drivers say yes to 16 kHz and then refuse it: the microphone's own format is the second try.
        reasons = []
        for audio_format in (wanted, default.preferredFormat()):
            reason = self._open(default, audio_format)
            if not reason:
                return True
            reasons.append(reason)
        log.error("Microfone '%s' não abriu: %s", default.description(), "; ".join(reasons))
        self.failed.emit(f"O microfone \"{default.description()}\" não abriu ({reasons[-1]}). Veja se outro programa "
                         "o está usando e se, em Configurações do Windows > Privacidade e segurança > Microfone, os "
                         "aplicativos da área de trabalho podem usá-lo.")
        return False

    def _open(self, device, audio_format) -> str:
        """"" when the microphone is open, or the reason it is not."""
        # QtAudio, not QAudio: both have an Error enum and their members are never equal.
        from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QtAudio
        kind = {QAudioFormat.SampleFormat.Int16: "int16", QAudioFormat.SampleFormat.Int32: "int32",
                QAudioFormat.SampleFormat.Float: "float32"}.get(audio_format.sampleFormat())
        if kind is None or not device.isFormatSupported(audio_format):
            return "formato não suportado"
        self._source = QAudioSource(device, audio_format, self)
        self._device = self._source.start()
        error = self._source.error()
        if self._device is None or error in (QtAudio.Error.OpenError, QtAudio.Error.IOError, QtAudio.Error.FatalError):
            self.stop()
            return error.name
        self._format = (audio_format.sampleRate(), audio_format.channelCount(), kind)
        self._device.readyRead.connect(self._read)
        return ""

    def _read(self) -> None:
        if self._device is None:
            return
        raw = bytes(self._device.readAll().data())
        if raw:
            rate, channels, kind = self._format
            if (rate, channels, kind) != (SAMPLE_RATE, 1, "int16"):
                raw = to_mono_16k(raw, rate, channels, kind)
            self.data.emit(raw)

    def stop(self) -> None:
        source, self._source, self._device = self._source, None, None
        if source is not None:
            source.stop()
            source.deleteLater()


def check_model(folder: Path) -> None:
    """The model is what was published: another file with the same name is not loaded."""
    for name, expected in MODEL_FILES.items():
        with open(folder / name, "rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != expected:
                raise ValueError(f"o arquivo {name} não confere com o publicado")


class WhisperEar(QObject):
    """Transcribes a phrase in a thread; the model stays loaded between phrases."""
    heard = Signal(int, str, str)         # ticket, text, problem
    prepared = Signal(str)                # problem ("" = the model is ready)

    def __init__(self, folder: Callable[[], Path] = models_folder, parent=None) -> None:
        super().__init__(parent)
        self._folder, self._model, self._lock = folder, None, threading.Lock()
        self.name = ""          # what the user calls the assistant: a word the transcription would not expect

    @staticmethod
    def installed() -> bool:
        return importlib.util.find_spec("faster_whisper") is not None

    def model_path(self) -> Path:
        return self._folder() / f"whisper-{MODEL}"

    def downloaded(self) -> bool:
        path = self.model_path()
        return (path / "model.bin").is_file() and (path / "config.json").is_file()

    def _load(self):
        with self._lock:
            if self._model is None:
                from faster_whisper import WhisperModel
                self._model = WhisperModel(str(self.model_path()), device="cpu", compute_type="int8",
                                           cpu_threads=max(2, min(8, (os.cpu_count() or 4) // 2)))
            return self._model

    def prepare(self) -> None:
        """Download the model if needed (the user asked for it) and load it."""
        def work() -> None:
            try:
                if not self.downloaded():
                    os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"    # without a console there is nowhere to draw
                    from faster_whisper.utils import download_model
                    folder = self.model_path()
                    arriving = folder.with_name(folder.name + ".baixando")
                    arriving.mkdir(parents=True, exist_ok=True)
                    download_model(MODEL, output_dir=str(arriving), revision=MODEL_REVISION)
                    try:
                        check_model(arriving)
                    except ValueError:
                        shutil.rmtree(arriving, ignore_errors=True)      # the next try starts from nothing
                        raise
                    folder.mkdir(exist_ok=True)
                    for name in sorted(MODEL_FILES, key="model.bin".__eq__):      # model.bin last: it says the model is here
                        swap(arriving / name, folder / name)
                    shutil.rmtree(arriving, ignore_errors=True)
                self._load()
            except Exception as error:    # network, disk, antivirus: the reason goes to the log
                log.exception("Falha ao preparar a transcrição")
                self.prepared.emit(f"Não foi possível preparar a voz ({type(error).__name__}). "
                                   "Confira a internet e tente de novo.")
            else:
                self.prepared.emit("")
        threading.Thread(target=work, name="pluribus-voz", daemon=True).start()

    def transcribe(self, ticket: int, audio: bytes) -> None:
        def work() -> None:
            try:
                hint = f"{self.name}, {HINT}" if self.name else HINT
                import numpy as np
                samples = np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768.0
                samples = np.concatenate([samples, np.zeros(SAMPLE_RATE // 4, np.float32)])  # clipped endings
                parts, _ = self._load().transcribe(samples, language="pt", beam_size=2, without_timestamps=True,
                                                   initial_prompt=hint, condition_on_previous_text=False)
                text = " ".join(part.text.strip() for part in parts if part.no_speech_prob < 0.7).strip()
            except Exception as error:
                log.exception("Falha na transcrição")
                self.heard.emit(ticket, "", f"Não consegui transcrever ({type(error).__name__}).")
            else:
                self.heard.emit(ticket, text, "")
        threading.Thread(target=work, name="pluribus-transcricao", daemon=True).start()


class WindowsMouth(QObject):
    """Reads aloud with a Portuguese voice installed in Windows."""
    finished = Signal()
    streams = False          # says the whole text at once

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._speech = None
        self._speaking = False
        self.problem = ""

    def _open(self) -> bool:
        if self._speech is not None:
            return True
        try:
            from PySide6.QtCore import QLocale
            from PySide6.QtTextToSpeech import QTextToSpeech
            engines = QTextToSpeech.availableEngines()
            engine = next((name for name in ("winrt", "sapi") if name in engines),
                          next((name for name in engines if name != "mock"), None))
            if engine is None:
                self.problem = "O Windows não ofereceu nenhuma voz."
                return False
            speech = QTextToSpeech(engine, self)
            locales = [locale for locale in speech.availableLocales()
                       if locale.language() == QLocale.Language.Portuguese]
            brazil = [locale for locale in locales if locale.territory() == QLocale.Country.Brazil]
            if not locales:
                self.problem = ("Não há voz em português no Windows. Instale em Configurações > Hora e idioma > "
                                "Fala > Adicionar vozes.")
                return False
            speech.setLocale((brazil or locales)[0])
            speech.stateChanged.connect(self._state)
        except Exception:
            log.exception("Falha ao abrir a voz do Windows")
            self.problem = "Não foi possível abrir a voz do Windows."
            return False
        self._speech, self.problem = speech, ""
        return True

    def say(self, text: str) -> bool:
        if not text or not self._open():
            return False
        self._speaking = True
        self._speech.say(text)
        return True

    def _state(self, state) -> None:
        from PySide6.QtTextToSpeech import QTextToSpeech
        if self._speaking and state in (QTextToSpeech.State.Ready, QTextToSpeech.State.Error):
            self._speaking = False
            self.finished.emit()

    def stop(self) -> None:
        self._speaking = False
        if self._speech is not None:
            self._speech.stop()


def pip_arguments(package: str) -> list[str]:
    """Only from PyPI, only ready files and only those of the list; what the PC has configured for pip is ignored."""
    return ["-m", "pip", "--isolated", "install", "--disable-pip-version-check", "--no-input", "--only-binary=:all:", "--require-hashes",
            "--index-url", "https://pypi.org/simple", "-r", str(Path(__file__).with_name(package))]


class Installer(QObject):
    """Installs the transcription package into the app's own Python, with pip, when the user clicks."""
    finished = Signal(str)       # problem

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._process: QProcess | None = None

    def start(self, package: str = PACKAGE) -> None:
        if self._process is not None:
            return
        python = Path(sys.executable)
        if python.name.lower() == "pythonw.exe":
            python = python.with_name("python.exe")
        self._process = QProcess(self)
        self._process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self._process.finished.connect(lambda code, _status: self._done(code))
        self._process.errorOccurred.connect(
            lambda error: self._done(1) if error == QProcess.ProcessError.FailedToStart else None)
        self._process.start(str(python), pip_arguments(package))

    def _done(self, code: int) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        output = bytes(process.readAll().data()).decode("utf-8", "replace")
        process.deleteLater()
        importlib.invalidate_caches()
        if code:
            log.error("pip terminou com erro: %s", output[-1500:])
        self.finished.emit("" if code == 0
                           else "Não foi possível instalar o componente de voz. Confira a internet e tente de novo.")

    def stop(self) -> None:
        process, self._process = self._process, None
        if process is not None:
            process.kill()
            process.waitForFinished(2000)


class Voice(QObject):
    """What the assistant uses: listen → phrase → text, and say. One state at a time."""
    stateChanged = Signal(str)       # off, preparing, ready, listening, hearing, transcribing, speaking
    levelChanged = Signal(float)
    phrase = Signal(str)             # what the user said
    silence = Signal()               # nobody spoke; the microphone closed
    spoken = Signal()                # finished reading aloud
    problem = Signal(str)
    voiceChanged = Signal(str, str)  # the neural voice: "preparing", "ready" or "failed", and the reason

    def __init__(self, microphone=None, ear=None, mouth=None, installer=None, parent=None) -> None:
        super().__init__(parent)
        self.microphone = microphone or Microphone(self)
        self.ear = ear or WhisperEar(parent=self)
        self.mouth = mouth or WindowsMouth(self)
        self.neural: NeuralMouth | None = None      # used only after it is ready; until then, Windows
        self._neural_state = ""                     # "", "preparing", "ready" or "failed"
        self._speaking_with = None
        self._installing = ""
        self._warming = False
        self.times: dict[str, float] = {}           # seconds of each stage of the last turn
        self._mark = 0.0
        self.installer = installer or Installer(self)
        self.detector = SpeechDetector()
        self._state, self._ticket, self._ready = "off", 0, False
        self.microphone.data.connect(self._on_data)
        self.microphone.failed.connect(self._fail)
        self.ear.heard.connect(self._on_heard)
        self.ear.prepared.connect(self._on_prepared)
        self.mouth.finished.connect(lambda: self._on_spoken(self.mouth))
        self.installer.finished.connect(self._on_installed)

    @property
    def state(self) -> str:
        return self._state

    def _set(self, state: str) -> None:
        if state != self._state:
            self._state = state
            self.stateChanged.emit(state)

    def _fail(self, message: str) -> None:
        self.microphone.stop()
        self._set("ready" if self._ready else "off")
        self.problem.emit(message)

    @property
    def ready(self) -> bool:
        return self._ready

    # ----- preparing (once) -----------------------------------------------------------------------
    def needs(self) -> str:
        """What the user has to accept before the first use: "package", "model" or ""."""
        return "package" if not self.ear.installed() else "" if self.ear.downloaded() else "model"

    def prepare(self) -> None:
        if self._ready or self._state == "preparing":
            return
        self._set("preparing")
        if self._warming:
            return                 # already loading since the app opened
        if self.ear.installed():
            self.ear.prepare()
        else:
            self._installing = "ear"
            self.installer.start()

    def warm(self) -> None:
        """Load what is already on this PC, without telling: the first question is then as fast as the others."""
        if not self._ready and self._state == "off" and self.ear.installed() and self.ear.downloaded():
            self._warming = True
            self.ear.prepare()

    def _on_installed(self, problem: str) -> None:
        what, self._installing = self._installing, ""
        if what == "mouth":
            if self.neural is None:
                return
            if problem:
                self._voice_is("failed", problem)
            else:
                self.neural.prepare()
            return
        if problem:
            self._fail(problem)
        else:
            self.ear.prepare()
        if self.neural is not None and self._neural_state == "preparing" and not engine_installed():
            self._installing = "mouth"           # it was waiting for this installation to end
            self.installer.start(NEURAL_PACKAGE)

    def _on_prepared(self, problem: str) -> None:
        asked = self._state == "preparing"
        self._warming = False
        if problem:
            if asked:
                self._fail(problem)
            return
        self._ready = True
        self._set("ready")

    # ----- the neural voice ------------------------------------------------------------------------
    def use_neural(self, mouth: NeuralMouth | None, download: bool = False) -> None:
        """Change the voice; None = Windows. `download`: the user asked, so what is missing may be fetched."""
        if self._speaking_with is not None:
            self.cancel()
        if self.neural is not None:
            self.neural.release()
        self.neural, self._neural_state = mouth, ""
        if mouth is None:
            return
        mouth.setParent(self)
        mouth.finished.connect(lambda: self._on_spoken(mouth))
        mouth.started.connect(lambda: self._on_sound(mouth))
        mouth.prepared.connect(lambda problem: self._on_mouth_ready(mouth, problem))
        if mouth.ready:
            self._voice_is("preparing")
            mouth.prepare()
        elif download:
            self._voice_is("preparing")
            if engine_installed():
                mouth.prepare()
            elif not self._installing:
                self._installing = "mouth"
                self.installer.start(NEURAL_PACKAGE)

    def _on_mouth_ready(self, mouth, problem: str) -> None:
        if mouth is self.neural:
            self._voice_is("failed" if problem else "ready", problem)

    def _voice_is(self, state: str, detail: str = "") -> None:
        self._neural_state = state
        self.voiceChanged.emit(state, detail)

    @property
    def neural_state(self) -> str:
        return self._neural_state if self.neural is not None else ""

    @property
    def neural_ready(self) -> bool:
        return self.neural_state == "ready"

    # ----- listening ------------------------------------------------------------------------------
    def listen(self) -> bool:
        if not self._ready or self._state in ("listening", "hearing"):
            return False
        self._hush()
        self._ticket += 1
        self.detector.reset()
        self._set("listening")
        if not self.microphone.start():
            return False
        return True

    def _on_data(self, data: bytes) -> None:
        if self._state not in ("listening", "hearing"):
            return
        heard = self.detector.feed(data)
        self.levelChanged.emit(self.detector.level)
        if heard is Heard.SPEAKING:
            self._set("hearing")
        elif heard is Heard.WAITING:
            self._set("listening")
        elif heard is Heard.PHRASE:
            self._transcribe()
        elif heard is Heard.NOTHING:
            self.microphone.stop()
            self._set("ready")
            self.silence.emit()

    def finish_phrase(self) -> None:
        """The user clicked while speaking: use what was heard so far."""
        if self._state == "hearing":
            self._transcribe()

    def _transcribe(self) -> None:
        self.microphone.stop()
        self.levelChanged.emit(0.0)
        self._set("transcribing")
        self.times, self._mark = {"pausa": PAUSE_MS / 1000}, time.monotonic()
        self.ear.transcribe(self._ticket, self.detector.audio)

    def _on_heard(self, ticket: int, text: str, problem: str) -> None:
        if ticket != self._ticket or self._state != "transcribing":
            return
        self._set("ready")
        self._stage("transcrever")
        if problem:
            self.problem.emit(problem)
        elif text:
            self.phrase.emit(text)
        else:
            self.silence.emit()

    # ----- speaking ---------------------------------------------------------------------------------
    def _stage(self, name: str) -> None:
        now = time.monotonic()
        if self._mark:
            self.times[name] = round(now - self._mark, 2)
        self._mark = now

    def _hush(self) -> None:
        mouth, self._speaking_with = self._speaking_with, None
        if mouth is not None:
            mouth.stop()
        self.mouth.stop()

    @property
    def streams(self) -> bool:
        """Can speak while the answer is still being written."""
        return self.neural_ready

    def speak(self, sentence: str) -> None:
        """One more sentence of the answer in progress (only when `streams`)."""
        if self._speaking_with is None:
            self.microphone.stop()
            self._speaking_with = self.neural
            self.neural.begin()
            self._stage("ia")            # until the first sentence was written
        self._speaking_with.add(sentence)

    def speak_end(self) -> bool:
        """The answer is complete; `spoken` comes when the last sentence was heard."""
        if self._speaking_with is None:
            return False
        self._speaking_with.end()
        self._set("speaking")
        self._watch(120_000)
        return True

    def say(self, text: str, private: bool = False) -> bool:
        """A whole text at once. `private`: it must not leave the PC, whatever the chosen voice."""
        self.microphone.stop()
        self._hush()
        mouth = self.neural if self.neural_ready else self.mouth
        self._stage("ia")
        here = private and mouth is self.neural and mouth.leaves_pc
        if here and not mouth.has_local:
            mouth, here = self.mouth, False
        if not (mouth.say(text, True) if here else mouth.say(text)):
            if mouth.problem:
                self.problem.emit(mouth.problem)
            return False
        self._speaking_with = mouth
        self._set("speaking")
        self._watch(20_000 + len(text) * 120)
        return True

    def _watch(self, milliseconds: int) -> None:
        """A voice engine that never reports the end must not leave the assistant stuck."""
        ticket = self._ticket = self._ticket + 1
        QTimer.singleShot(milliseconds, self,
                          lambda: self._on_spoken(self._speaking_with) if ticket == self._ticket else None)

    def _on_sound(self, mouth) -> None:
        if mouth is self._speaking_with:
            self._stage("voz")
            self._set("speaking")

    def _on_spoken(self, mouth) -> None:
        if self._speaking_with is None or mouth is not self._speaking_with:
            return
        self._speaking_with = None
        if mouth.problem:
            self.problem.emit(mouth.problem)
        self._set("ready" if self._ready else "off")
        self.spoken.emit()

    def cancel(self) -> None:
        """Stop whatever the voice is doing (not the preparation)."""
        self._ticket += 1
        self.microphone.stop()
        self._hush()
        self.levelChanged.emit(0.0)
        if self._state != "preparing":
            self._set("ready" if self._ready else "off")

    def close(self) -> None:
        self.cancel()
        self.installer.stop()
