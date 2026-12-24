"""The voice against the real Qt types. A wrong enum here once refused every microphone (1.0.1)."""
import pytest
from PySide6 import QtMultimedia
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QLocale, QObject
from PySide6.QtMultimedia import QAudioFormat, QtAudio

from pluribus.desktop.voice import Microphone, WindowsMouth
from tests.fakes_ai import app


def _format(rate, channels, kind):
    value = QAudioFormat()
    value.setSampleRate(rate)
    value.setChannelCount(channels)
    value.setSampleFormat(kind)
    return value


@pytest.fixture
def audio(monkeypatch):
    app()

    class Device:
        accepts = lambda self, f: True

        def isNull(self):
            return False

        def description(self):
            return "Microfone USB"

        def isFormatSupported(self, f):
            return self.accepts(f)

        def preferredFormat(self):
            return _format(48_000, 2, QAudioFormat.SampleFormat.Float)

    class Source(QObject):
        results, opened = [], []

        def __init__(self, device, audio_format, parent):
            super().__init__(parent)
            self.code = self.results.pop(0) if self.results else QtAudio.Error.NoError
            self.opened.append(audio_format.sampleRate())

        def start(self):
            self.io = QBuffer(self)
            self.io.setData(QByteArray(b"\1\0" * 1600))
            self.io.open(QIODevice.OpenModeFlag.ReadOnly)
            return self.io

        def error(self):
            return self.code       # the type the real QAudioSource returns

        def stop(self):
            pass

    device = Device()
    Source.results, Source.opened = [], []
    monkeypatch.setattr(QtMultimedia, "QAudioSource", Source)
    monkeypatch.setattr(QtMultimedia.QMediaDevices, "defaultAudioInput", staticmethod(lambda: device))
    return device, Source


def test_a_working_microphone_opens_and_gives_audio(audio):
    mic, problems, pieces = Microphone(), [], []
    mic.failed.connect(problems.append)
    mic.data.connect(pieces.append)
    assert mic.start() and problems == []
    mic._device.readyRead.emit()
    assert pieces == [b"\1\0" * 1600]


def test_the_own_format_is_tried_when_16_khz_is_refused(audio):
    _, source = audio
    source.results[:] = [QtAudio.Error.OpenError]
    mic = Microphone()
    assert mic.start() and source.opened == [16_000, 48_000] and mic._format == (48_000, 2, "float32")


def test_a_real_failure_says_which_microphone_and_why(audio):
    _, source = audio
    source.results[:] = [QtAudio.Error.OpenError, QtAudio.Error.OpenError]
    mic, problems = Microphone(), []
    mic.failed.connect(problems.append)
    assert not mic.start() and "Microfone USB" in problems[0] and "OpenError" in problems[0]


def test_the_speech_engine_with_the_real_qt_types(monkeypatch):
    from PySide6.QtTextToSpeech import QTextToSpeech
    app()
    if "mock" not in QTextToSpeech.availableEngines():
        pytest.skip("sem o motor de teste do Qt")
    brazil = QLocale(QLocale.Language.Portuguese, QLocale.Country.Brazil)
    assert brazil.territory() == QLocale.Country.Brazil and brazil.language() == QLocale.Language.Portuguese
    speech = QTextToSpeech("mock")
    states = []
    speech.stateChanged.connect(states.append)
    speech.say("um dois")
    from PySide6.QtTest import QTest
    QTest.qWait(600)
    assert QTextToSpeech.State.Speaking in states and states[-1] == QTextToSpeech.State.Ready
    mouth, done = WindowsMouth(), []
    mouth.finished.connect(lambda: done.append(1))
    mouth._speaking = True
    for state in states:
        mouth._state(state)
    assert done == [1]
