"""1.0: the user's ElevenLabs voice, against a local server that answers like the service."""
import http.server
import json
import logging
import threading

import pytest
from PySide6.QtTest import QTest

import pluribus.desktop.cloud_voice as cv
import pluribus.desktop.neural_voice as nv
from pluribus.desktop.secret_store import MemorySecrets
from pluribus.settings import CLOUD_MODELS, SettingsStore, UserSettings
from tests.fakes_ai import pump
from tests.test_assistant_bridge import Bench, _speak
from tests.test_fast_voice import FakeEngine, FakeSpeaker, _wait

KEY = "sk_" + "a1" * 20
VOICE = cv.CloudVoice("abcDEF123456", "Minha voz")


class Server:
    def __init__(self):
        self.asked, self.fail, self.silent = [], None, False
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _answer(self):
                body = self.rfile.read(int(self.headers.get("content-length", 0)))
                outer.asked.append((self.path, self.headers.get("xi-api-key"), json.loads(body) if body else None))
                if outer.fail and (outer.fail[0] in self.path):
                    status, data = outer.fail[1], json.dumps(outer.fail[2]).encode()
                    self.send_response(status)
                    if status == 302:
                        self.send_header("location", "/v2/voices")
                elif self.path.startswith("/v1/text-to-speech/"):
                    data = b"" if outer.silent else b"\1\0" * 20_001
                    self.send_response(200)
                elif self.path.startswith("/v2/voices"):
                    data = json.dumps({"voices": [
                        {"voice_id": "premade00001", "name": "Ana", "category": "premade"},
                        {"voice_id": "../../x", "name": "estranha", "category": "generated"},
                        {"voice_id": VOICE.voice_id, "name": "Minha voz", "category": "generated"}]}).encode()
                    self.send_response(200)
                elif self.path.endswith("/settings"):
                    data = json.dumps({"stability": 0.4, "similarity_boost": 0.9, "speed": 1.0, "novo": "x"}).encode()
                    self.send_response(200)
                else:
                    data = json.dumps({"character_count": 1234, "character_limit": 10000}).encode()
                    self.send_response(200)
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            do_GET = do_POST = _answer

            def log_message(self, *args):
                pass
        self.http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def service(self, key):
        return cv.ElevenLabs(key, f"http://127.0.0.1:{self.http.server_port}")

    @property
    def spoken(self):
        return [body["text"] for path, _, body in self.asked if "/text-to-speech/" in path]


@pytest.fixture
def server(monkeypatch):
    for name in ("http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
    made = Server()
    yield made
    made.http.shutdown()


def _mouth(server, tmp_path, monkeypatch, local=True, speed=1.0, voice=VOICE):
    engine, speaker = FakeEngine(), FakeSpeaker()
    monkeypatch.setattr(cv, "engine_installed", lambda: local)
    monkeypatch.setattr(cv, "voice_ready", lambda chosen, folder: local and chosen.key == "faber")
    mouth = cv.CloudMouth(voice, speed, lambda: KEY, lambda: tmp_path, speaker, server.service, lambda chosen, folder: engine)
    return mouth, engine, speaker


def _use(b, mouth):
    b.voice.use_neural(mouth)
    _wait(lambda: b.voice.neural_ready)


# ----- the service -----

def test_the_calls_are_the_documented_ones(server):
    client = server.service(KEY)
    assert client.voices() == [(VOICE.voice_id, "Minha voz", True), ("premade00001", "Ana", False)]     # own first; odd ids out
    assert client.credits() == (1234, 10000)
    assert client.settings(VOICE.voice_id) == {"stability": 0.4, "similarity_boost": 0.9, "speed": 1.0}
    sound = list(client.speak(VOICE, "Olá.", {"speed": 1.15}))
    assert b"".join(sound) == b"\1\0" * 20_001 and len(sound) > 1 and all(len(piece) % 2 == 0 for piece in sound)
    path, key, body = server.asked[-1]
    assert path == f"/v1/text-to-speech/{VOICE.voice_id}/stream?output_format=pcm_22050" and key == KEY
    assert body == {"text": "Olá.", "model_id": "eleven_flash_v2_5", "language_code": "pt", "voice_settings": {"speed": 1.15}}
    assert tuple(key for key, _ in cv.MODELS) == CLOUD_MODELS and cv.API.startswith("https://")


@pytest.mark.parametrize("status, detail, said, lasting", [
    (401, {"code": "invalid_api_key"}, "chave não é válida", True), (402, {"code": "insufficient_credits"}, "créditos acabaram", True),
    (401, {"status": "quota_exceeded"}, "créditos acabaram", True), (403, {"code": "subscription_required"}, "plano pago", True),
    (429, {"code": "concurrent_limit_exceeded"}, "ao mesmo tempo", False), (500, "texto", "serviço falhou", False),
    (302, {}, "falhou", False)])
def test_every_refusal_is_told_in_plain_words(server, status, detail, said, lasting, caplog):
    server.fail = ("/v1/text", status, {"detail": detail})
    with caplog.at_level(logging.DEBUG), pytest.raises(cv.CloudError) as caught:
        list(server.service(KEY).speak(VOICE, "Segredo da frase."))
    if status != 302:
        assert said in str(caught.value) and caught.value.lasting is lasting
    assert len(server.asked) == 1                                   # a redirect is not followed with the key
    assert KEY not in caplog.text and "Segredo" not in caplog.text


def test_no_internet_and_odd_keys(server):
    with pytest.raises(cv.CloudError) as caught:
        cv.ElevenLabs(KEY, "http://127.0.0.1:9").voices()
    assert "internet" in str(caught.value) and not caught.value.lasting
    with pytest.raises(cv.CloudError):
        server.service("chave\r\nX-Outra: 1" + "a" * 20).voices()
    assert server.asked == []


# ----- speaking -----

def test_the_answer_is_said_with_the_users_voice(server, tmp_path, monkeypatch):
    b = Bench(tmp_path, lambda c, p: "Primeira frase completa. Segunda frase completa.", installed=("agy",))
    mouth, engine, speaker = _mouth(server, tmp_path, monkeypatch, speed=1.3)
    _use(b, mouth)
    b.ear.says = "explique a fotossíntese"
    b.bridge.toggleVoice()
    _speak(b)
    _wait(lambda: speaker.closed)
    assert server.spoken == ["Primeira frase completa.", "Segunda frase completa."] and engine.texts == [] and b.mouth.said == []
    assert speaker.rate == cv.RATE and len(speaker.played) >= 4
    assert server.asked[-1][2]["voice_settings"] == {"stability": 0.4, "similarity_boost": 0.9, "speed": 1.2}   # its own limit
    speaker.finished.emit()
    assert b.bridge.phase == "listening" and b.bridge.notice == ""


def test_what_came_only_from_the_brain_never_goes(server, tmp_path, monkeypatch):
    for local in (True, False):
        b = Bench(tmp_path / str(local))
        mouth, engine, speaker = _mouth(server, tmp_path, monkeypatch, local)
        _use(b, mouth)
        b.ear.says = "procure corrida no cérebro"
        b.bridge.toggleVoice()
        _speak(b)
        assert "interesses.md" in b.last["text"]
        if local:
            _wait(lambda: speaker.closed)
            assert engine.texts and b.mouth.said == []
        else:
            assert len(b.mouth.said) == 1
        b.voice.cancel()
    assert server.spoken == []


def test_a_sentence_with_sensitive_data_stays(server, tmp_path, monkeypatch):
    mouth, engine, speaker = _mouth(server, tmp_path, monkeypatch)
    mouth.say("Esta frase pode ir normalmente. O CPF dele é 529.982.247-25 mesmo.")
    _wait(lambda: speaker.closed)
    assert server.spoken == ["Esta frase pode ir normalmente."] and len(engine.texts) == 1 and "529" in engine.texts[0]
    mouth, engine, speaker = _mouth(server, tmp_path, monkeypatch, local=False)
    mouth.say("O CPF dele é 529.982.247-25 mesmo.")
    ended = []
    mouth.finished.connect(lambda: ended.append(mouth.problem))
    _wait(lambda: ended)
    assert len(server.spoken) == 1 and "sensíveis" in ended[0]


def test_when_the_service_stops_the_voice_of_this_pc_goes_on(server, tmp_path, monkeypatch):
    mouth, engine, speaker = _mouth(server, tmp_path, monkeypatch)
    server.fail = ("/v1/text", 402, {"detail": {"code": "insufficient_credits"}})
    mouth.say("Primeira frase completa. Segunda frase completa.")
    _wait(lambda: speaker.closed)
    assert engine.texts == ["Primeira frase completa.", "Segunda frase completa."] and len(server.spoken) == 1      # asked once
    speaker.finished.emit()
    assert "créditos acabaram" in mouth.problem and "voz deste PC" in mouth.problem
    speaker.closed = False
    mouth.say("Terceira frase completa.")
    _wait(lambda: speaker.closed)
    speaker.finished.emit()
    assert mouth.problem == "" and len(server.spoken) == 1                                                       # told once
    server.fail = None
    mouth.try_again()
    speaker.closed = False
    mouth.say("Quarta frase completa.")
    _wait(lambda: speaker.closed)
    assert server.spoken[-1] == "Quarta frase completa." and len(engine.texts) == 3


def test_without_a_voice_of_this_pc_windows_takes_over(server, tmp_path, monkeypatch):
    b = Bench(tmp_path, lambda c, p: "Uma resposta completa.", installed=("agy",))
    mouth, _, speaker = _mouth(server, tmp_path, monkeypatch, local=False)
    _use(b, mouth)
    server.fail = ("/v1/text", 500, {})
    b.ear.says = "explique a fotossíntese"
    b.bridge.toggleVoice()
    _speak(b)
    _wait(lambda: b.voice.neural_state == "failed")
    _wait(lambda: "ElevenLabs" in b.bridge.notice)
    b.bridge.toggleVoice()
    _speak(b)
    assert b.mouth.said == ["Uma resposta completa."]


def test_stopping_stops_the_download(server, tmp_path, monkeypatch):
    mouth, _, speaker = _mouth(server, tmp_path, monkeypatch)
    mouth.say("Primeira frase completa. Segunda frase completa.")
    _wait(lambda: speaker.played)
    mouth.stop()
    QTest.qWait(80)
    assert speaker.played == []


# ----- the settings -----

def test_connecting_choosing_and_leaving(server, tmp_path, monkeypatch):
    from pluribus.desktop.app import MainWindow
    from pluribus.desktop.voice import Voice
    from tests.test_assistant_bridge import FakeEar, FakeInstaller, FakeMic, FakeMouth
    from tests.test_home_qml import _service
    from tests.fakes_ai import FakeAi
    store, secrets = SettingsStore(tmp_path / "settings.json"), MemorySecrets()
    account = cv.CloudAccount(secrets, server.service)
    w = MainWindow(None, _service(), store, lambda: True, ai=FakeAi(lambda c, p: "").service, cloud_account=account,
                   voice=Voice(FakeMic(), FakeEar(), FakeMouth(), FakeInstaller()), data_folder=tmp_path / "dados")
    used = []
    w.voice.use_neural = lambda mouth, download=False: used.append(mouth and mouth.voice)
    w.show()
    w.show_page("settings")
    assert not w.cloud_box.isVisible()
    w.voice_combo.setCurrentIndex(w.voice_combo.findData(cv.CLOUD_KEY))
    w._choose_voice()
    w.show_page("home")
    w.show_page("settings")
    assert not w.cloud_box.isVisible() and w.voice_combo.currentData() == "windows"      # not connected: nothing changed
    w.voice_combo.setCurrentIndex(w.voice_combo.findData(cv.CLOUD_KEY))
    w._choose_voice()
    assert w.cloud_box.isVisible() and used == [] and w.settings.voice == "windows" and server.asked == []
    w.cloud_box.key_edit.setText("curta")
    w.cloud_box.connect_button.click()
    assert "não parece uma chave" in w.cloud_box.status.text() and server.asked == []
    w.cloud_box.key_edit.setText(f"  {KEY} ")
    w.cloud_box.connect_button.click()
    _wait(lambda: used)
    assert used == [VOICE] and secrets.get(cv.SECRET) == KEY and w.cloud_box.key_edit.text() == ""
    assert "1.234 de 10.000" in w.cloud_box.status.text() and w.cloud_box.voices.count() == 2
    saved = (tmp_path / "settings.json").read_text(encoding="utf-8")
    assert store.load().settings.voice == "elevenlabs" and VOICE.voice_id in saved and KEY not in saved
    w.cloud_box.models.setCurrentIndex(1)
    w.cloud_box.models.activated.emit(1)
    assert used[-1].model == "eleven_v4"
    w.cloud_box.leave_button.click()
    assert secrets.get(cv.SECRET) == "" and used[-1] is None and store.load().settings.voice == "windows"
    assert w.cloud_box.key_row.isVisible() and not w.cloud_box.voice_row.isVisible()
    w.close()
    pump()


def test_a_refused_key_is_not_kept(server):
    secrets, got = MemorySecrets(), []
    server.fail = ("/v2/voices", 401, {"detail": {"code": "invalid_api_key"}})
    account = cv.CloudAccount(secrets, server.service)
    account.listed.connect(lambda voices, credits, problem: got.append(problem))
    account.connect_with(KEY)
    _wait(lambda: got)
    assert "chave não é válida" in got[0] and account.key == ""


def test_the_settings_refuse_odd_values():
    with pytest.raises(ValueError):
        UserSettings(cloud_voice_id="../x")
    with pytest.raises(ValueError):
        UserSettings(cloud_model="outro")


@pytest.mark.skipif(nv.os.name != "nt", reason="Cofre do Windows")
def test_the_windows_vault():
    from pluribus.desktop.secret_store import WindowsSecrets
    vault, name = WindowsSecrets(), "teste-automatico"
    try:
        assert vault.set(name, "valor-ção") and vault.get(name) == "valor-ção"
    finally:
        assert vault.forget(name)
    assert vault.get(name) == "" and vault.forget(name)
