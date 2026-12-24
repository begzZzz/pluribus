"""Neural voices in Portuguese that run on this PC (1.0).

Two families, both free: Piper (light: a sentence in a fraction of a second) and Kokoro (heavier,
more expression). The user picks one in Configurações; only then the engine is installed and
that voice is downloaded, from the public GitHub releases and checked by SHA-256. After that
nothing leaves the PC. The text becomes phonemes with espeak-ng, which comes with the engine.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import logging
import os
import re
import tarfile
import threading
import time
import unicodedata
import urllib.request
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QTimer, Signal

from pluribus.assistant.speech import SentenceFeed

log = logging.getLogger(__name__)
PACKAGE = "voz-falar.txt"               # kokoro-onnx, with exact versions and hashes: brings onnxruntime, espeak-ng and the phonemes
_PIPER = "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/vits-piper-pt_BR-{0}-medium.tar.bz2"
_KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
_KOKORO_FILES = (
    ("kokoro-v1.0.int8.onnx", "6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb"),
    ("voices-v1.0.bin", "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"))


@dataclass(frozen=True)
class NeuralVoice:
    key: str
    label: str
    family: str          # "piper" or "kokoro"
    name: str            # inside the family
    size: str
    sha256: str = ""


VOICES = (
    NeuralVoice("dora", "Dora (feminina, mais expressiva)", "kokoro", "pf_dora", "120 MB"),
    NeuralVoice("alex", "Alex (masculina, mais expressiva)", "kokoro", "pm_alex", "120 MB"),
    NeuralVoice("santa", "Santa (masculina, mais expressiva)", "kokoro", "pm_santa", "120 MB"),
    NeuralVoice("faber", "Faber (masculina, mais rápida)", "piper", "faber", "65 MB",
                "7add3f923ad6bc25ca8a192805fd1a64d1b3893e4611c4a9719545a825039a83"),
    NeuralVoice("cadu", "Cadu (masculina, mais rápida)", "piper", "cadu", "65 MB",
                "aba78157d4b89acc17ddef15a70f4b2474f4c189d4de6035002ac7fec9d5d303"),
    NeuralVoice("jeff", "Jeff (masculina, mais rápida)", "piper", "jeff", "65 MB",
                "da4c870fc7b20600c74261b3e1dd1c816da2ce063e18c46e1f2cd86dea88f3f0"),
)
VOICE_KEYS = tuple(voice.key for voice in VOICES)


def voice_by_key(key: str) -> NeuralVoice | None:
    return next((voice for voice in VOICES if voice.key == key), None)


def engine_installed() -> bool:
    return importlib.util.find_spec("kokoro_onnx") is not None


# ----- files -----------------------------------------------------------------------------------------

_downloading = threading.Lock()      # one at a time: on Windows two copies of the same file block each other


def _discard(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:                  # still held by the antivirus: it stays there, and hides no other error
        log.warning("Não foi possível apagar %s", path.name)


def _replace(source: Path, target: Path, wait: float = 0.5) -> None:
    """On Windows the antivirus may hold a file that has just been written, for a moment."""
    for attempt in range(10):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(wait)


def _fetch(url: str, target: Path, sha256: str) -> None:
    """Download next to the target, check, and only then take its place."""
    temporary = target.with_name(target.name + ".baixando")
    digest = hashlib.sha256()
    try:
        with urllib.request.urlopen(url, timeout=60) as source, open(temporary, "wb") as out:  # noqa: S310 (https)
            while block := source.read(1 << 20):
                digest.update(block)
                out.write(block)
        if digest.hexdigest() != sha256:
            raise ValueError("o arquivo baixado não confere")
        _replace(temporary, target)
    finally:
        _discard(temporary)


def voice_files(voice: NeuralVoice, folder: Path) -> tuple[Path, ...]:
    if voice.family == "kokoro":
        return tuple(folder / "kokoro" / name for name, _ in _KOKORO_FILES)
    model = folder / "piper" / f"{voice.name}.onnx"
    return model, model.with_name(model.name + ".json")


def voice_ready(voice: NeuralVoice, folder: Path) -> bool:
    return all(path.is_file() for path in voice_files(voice, folder))


def download_voice(voice: NeuralVoice, folder: Path) -> None:
    """Whoever comes while the same voice is being downloaded waits, and finds it ready."""
    with _downloading:
        if not voice_ready(voice, folder):
            _download(voice, folder)


def _download(voice: NeuralVoice, folder: Path) -> None:
    files = voice_files(voice, folder)
    files[0].parent.mkdir(parents=True, exist_ok=True)
    if voice.family == "kokoro":
        for path, (name, sha256) in zip(files, _KOKORO_FILES):
            if not path.is_file():
                _fetch(_KOKORO + name, path, sha256)
        return
    package = files[0].with_suffix(".tar.bz2")
    try:
        _fetch(_PIPER.format(voice.name), package, voice.sha256)
        inside = f"pt_BR-{voice.name}-medium.onnx"
        with tarfile.open(package) as archive:
            wanted = {member.name.rsplit("/", 1)[-1]: member for member in archive if member.isfile()}
            for path, name in zip(files, (inside, inside + ".json")):   # only these two, by content
                partial = path.with_name(path.name + ".parte")
                partial.write_bytes(archive.extractfile(wanted[name]).read())
                _replace(partial, path)
    finally:
        _discard(package)


# ----- text -> sound -------------------------------------------------------------------------------------

_NUMBERS = {"%": " por cento", "&": " e ", "+": " mais ", "=": " igual a "}


def readable(text: str) -> str:
    """Small things the phonemes get wrong in Portuguese: hours, money and signs."""
    text = re.sub(r"\b(\d{1,2}):00\b", r"\1 horas", text)
    text = re.sub(r"\b(\d{1,2}):(\d{2})\b", lambda m: f"{m[1]} e {int(m[2])}", text)
    text = re.sub(r"R\$\s?([\d.]+),00\b", r"\1 reais", text)
    text = re.sub(r"R\$\s?([\d.]+),(\d{2})", r"\1 reais e \2 centavos", text)
    text = re.sub(r"R\$\s?([\d.]+)", r"\1 reais", text)
    text = re.sub(r"(?<=\d)\.(?=\d{3}\b)", "", text)
    for sign, words in _NUMBERS.items():
        text = text.replace(sign, words)
    return re.sub(r"\s+", " ", text).strip()


class _Piper:
    def __init__(self, voice: NeuralVoice, folder: Path) -> None:
        import onnxruntime
        from kokoro_onnx.tokenizer import Tokenizer
        model, config = voice_files(voice, folder)
        self._config = json.loads(config.read_text(encoding="utf-8"))
        Tokenizer()           # points the phonemes to the espeak-ng that came with the engine
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = max(2, min(6, (os.cpu_count() or 4) // 2))
        self._session = onnxruntime.InferenceSession(str(model), options, providers=["CPUExecutionProvider"])
        self.rate = int(self._config["audio"]["sample_rate"])

    def create(self, text: str, speed: float):
        import numpy as np
        import phonemizer
        ids = self._config["phoneme_id_map"]
        sounds = phonemizer.phonemize(text, "pt-br", preserve_punctuation=True, with_stress=True,
                                      language_switch="remove-flags").strip()
        sequence = [*ids["^"], *ids["_"]]
        for symbol in unicodedata.normalize("NFD", sounds):
            if symbol in ids:
                sequence += [*ids[symbol], *ids["_"]]
        sequence += ids["$"]
        how = self._config["inference"]
        return self._session.run(None, {
            "input": np.array([sequence], np.int64), "input_lengths": np.array([len(sequence)], np.int64),
            "scales": np.array([how["noise_scale"], how["length_scale"] / speed, how["noise_w"]], np.float32),
        })[0].squeeze()


class _KokoroVoice:
    def __init__(self, voice: NeuralVoice, folder: Path) -> None:
        from kokoro_onnx import Kokoro
        model, voices = voice_files(voice, folder)
        self._kokoro, self._name, self.rate = Kokoro(str(model), str(voices)), voice.name, 24_000

    def create(self, text: str, speed: float):
        return self._kokoro.create(text, voice=self._name, speed=speed * 1.1, lang="pt-br")[0]


def load_voice(voice: NeuralVoice, folder: Path):
    return (_KokoroVoice if voice.family == "kokoro" else _Piper)(voice, folder)


def to_pcm(samples, rate: int = 22_050) -> bytes:
    """16-bit, with a common loudness (the voices differ a lot) and without the silence that the
    models leave around each sentence: it delays the first word and makes long gaps."""
    import numpy as np
    samples = np.asarray(samples, dtype=np.float32)
    peak = float(np.abs(samples).max()) if samples.size else 0.0
    if peak > 0.01:
        samples = samples * (0.75 / peak)
        loud = np.flatnonzero(np.abs(samples) > 0.012)
        edge = rate // 25                            # 40 ms, so no word is clipped
        samples = samples[max(0, loud[0] - edge): loud[-1] + 2 * edge]
    return (samples * 32767).astype(np.int16).tobytes()


# ----- playing ---------------------------------------------------------------------------------------------

class Speaker(QObject):
    """Plays 16-bit mono pieces one after the other, without gaps."""
    finished = Signal()
    started = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._sink = self._io = None
        self._pending = bytearray()
        self._closed = self._sounding = False
        self._timer = QTimer(self)
        self._timer.setInterval(25)
        self._timer.timeout.connect(self._pump)

    def open(self, rate: int) -> str:
        """"" when it can play, or why not."""
        from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices
        self.stop()
        device = QMediaDevices.defaultAudioOutput()
        if device.isNull():
            return "Nenhuma saída de som foi encontrada."
        audio_format = QAudioFormat()
        audio_format.setSampleRate(rate)
        audio_format.setChannelCount(1)
        audio_format.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        self._sink = QAudioSink(device, audio_format, self)
        self._sink.setBufferSize(rate // 5 * 2)           # 200 ms
        self._io = self._sink.start()
        if self._io is None:
            self.stop()
            return "Não foi possível abrir a saída de som."
        self._closed = self._sounding = False
        self._timer.start()
        return ""

    def add(self, pcm: bytes) -> None:
        self._pending += pcm

    def close_queue(self) -> None:
        """Nothing else comes: `finished` when the last piece was heard."""
        self._closed = True

    def _pump(self) -> None:
        from PySide6.QtMultimedia import QtAudio
        if self._sink is None:
            return
        room = min(self._sink.bytesFree(), len(self._pending)) // 2 * 2
        if room > 0:
            written = self._io.write(bytes(self._pending[:room]))
            del self._pending[: max(written, 0)]
            if not self._sounding:
                self._sounding = True
                self.started.emit()
        elif self._closed and not self._pending and self._sink.state() != QtAudio.State.ActiveState:
            self.stop()
            self.finished.emit()

    def stop(self) -> None:
        self._timer.stop()
        self._pending.clear()
        sink, self._sink, self._io = self._sink, None, None
        if sink is not None:
            sink.stop()
            sink.deleteLater()


class NeuralMouth(QObject):
    """Speaks sentence by sentence: the first one plays while the others are still being made."""
    finished = Signal()
    started = Signal()
    prepared = Signal(str)            # problem ("" = the voice is ready)
    _made = Signal(int, object, int)  # ticket, pcm (None = end), rate
    streams = True
    leaves_pc = False                 # True: the text goes to a service

    def __init__(self, voice: NeuralVoice, speed: float, folder: Callable[[], Path], speaker: Speaker | None = None,
                 loader=load_voice, parent=None) -> None:
        super().__init__(parent)
        self.voice, self.speed, self.problem = voice, speed, ""
        self._folder, self._loader = folder, loader
        self._speaker = speaker or Speaker(self)
        self._speaker.finished.connect(self._ended)
        self._speaker.started.connect(self.started)
        self._engine, self._lock = None, threading.Lock()
        self._ticket, self._open = 0, False
        self._queue: deque = deque()
        self._wake = threading.Condition()
        self._thread: threading.Thread | None = None
        self._made.connect(self._play)

    def set_speed(self, speed: float) -> None:
        self.speed = speed

    @property
    def ready(self) -> bool:
        return engine_installed() and voice_ready(self.voice, self._folder())

    def _load(self):
        with self._lock:
            if self._engine is None:
                self._engine = self._loader(self.voice, self._folder())
                self._engine.create("Oi.", 1.0)       # the first sentence is always slower: spend it now
            return self._engine

    def prepare(self) -> None:
        """Download the voice if needed and load it, in the background."""
        def work() -> None:
            try:
                if not voice_ready(self.voice, self._folder()):
                    download_voice(self.voice, self._folder())
                self._load()
            except Exception as error:       # network, disk, antivirus: details in the log
                log.exception("Falha ao preparar a voz %s", self.voice.key)
                self.prepared.emit(f"Não foi possível preparar a voz {self.voice.label.split(' (')[0]} "
                                   f"({type(error).__name__}). Clique em Ouvir para tentar de novo.")
            else:
                self.prepared.emit("")
        threading.Thread(target=work, name="pluribus-voz-neural", daemon=True).start()

    def release(self) -> None:
        """Another voice took its place: free the memory."""
        self.stop()
        self._engine = None

    # ----- one speech: begin, add sentences, end -----
    def begin(self) -> bool:
        self.stop()
        self._ticket += 1
        self._open = False
        with self._wake:
            self._queue.clear()
        if self._thread is None:
            self._thread = threading.Thread(target=self._work, name="pluribus-fala", daemon=True)
            self._thread.start()
        return True

    def add(self, text: str) -> None:
        self._put(readable(text))

    def end(self) -> None:
        self._put(None)

    def _put(self, item) -> None:
        with self._wake:
            self._queue.append((self._ticket, item))
            self._wake.notify()

    def say(self, text: str) -> bool:
        if not text:
            return False
        self.begin()
        feed = SentenceFeed()
        for sentence in feed.feed(text) + feed.finish():
            self.add(sentence)
        self.end()
        return True

    def _work(self) -> None:
        while True:
            with self._wake:
                while not self._queue:
                    self._wake.wait()
                ticket, text = self._queue.popleft()
            if ticket != self._ticket:
                continue
            if text is None:
                self._made.emit(ticket, None, 0)
                continue
            try:
                self._sound(ticket, text)
            except Exception:
                log.exception("Falha ao gerar a fala")     # this sentence stays only on the screen

    def _sound(self, ticket: int, text) -> None:
        """Make one sentence and send it to be played, in one piece or more."""
        engine = self._load()
        pcm = to_pcm(engine.create(text, self.speed), engine.rate) + b"\0" * (engine.rate // 5 * 2)
        self._made.emit(ticket, pcm, engine.rate)

    def _play(self, ticket: int, pcm, rate: int) -> None:
        if ticket != self._ticket:
            return
        if pcm is None:
            if self._open:
                self._speaker.close_queue()
            else:
                self._ended()            # nothing could be said
            return
        if not self._open:
            self.problem = self._speaker.open(rate)
            if self.problem:
                self._ticket += 1
                self.finished.emit()
                return
            self._open = True
        self._speaker.add(pcm)

    def _ended(self) -> None:
        self._open = False
        self.finished.emit()

    def stop(self) -> None:
        self._ticket += 1
        self._open = False
        self._speaker.stop()
