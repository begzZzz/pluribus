"""1.0: what an attacker could try against the user of Pluribus, kept as tests."""
import gc
import os
import random
import shutil
import sys
import time
import weakref
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QUrl  # noqa: E402
from PySide6.QtGui import QImage, QTextDocument  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pluribus.bridge.protocol import OPERATIONS, ProtocolError, check_request, decode  # noqa: E402
from pluribus.desktop.app import DocumentViewer  # noqa: E402
from pluribus.files import windows_program  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def test_a_document_of_the_memory_fetches_nothing(tmp_path):
    """On Windows, an image in \\\\server\\folder would send the user's sign-in to that server."""
    QApplication.instance() or QApplication([])
    picture = tmp_path / "x.png"
    QImage(5, 5, QImage.Format.Format_RGB32).save(str(picture))
    viewer = DocumentViewer()
    viewer.resize(300, 300)
    moved = []
    viewer.sourceChanged.connect(moved.append)
    viewer.setMarkdown(f"# Nota\n\n![a]({picture.as_uri()})\n\n![b](file://servidor/pasta/x.png)\n\n![c](//servidor/pasta/x.png)\n\ntexto")
    viewer.show()
    QApplication.processEvents()
    kind = QTextDocument.ResourceType.ImageResource.value
    for url in (picture.as_uri(), "file://servidor/pasta/x.png", "//servidor/pasta/x.png", "http://exemplo.com/x.png"):
        assert not viewer.loadResource(kind, QUrl(url))
    assert "texto" in viewer.toPlainText() and not viewer.openLinks() and not viewer.openExternalLinks() and moved == []


def test_the_bridge_refuses_whatever_is_not_a_request():
    chance = random.Random(1)
    good = [b'{"v":1,"op":"%s","text":"a"}' % op.encode() for op in OPERATIONS]
    for _ in range(20_000):
        line = bytearray(chance.choice(good))
        for _ in range(chance.randint(1, 6)):
            line[chance.randrange(len(line))] = chance.randrange(256)
        try:
            assert check_request(decode(bytes(line), 2_000)) in OPERATIONS
        except ProtocolError:
            pass
    for line in (b"[" * 100_000, b'{"v":1,"op":["take"]}', b'{"v":1,"op":{}}', b'{"v":true}', b"null", b"\xff\xfe", b""):
        with pytest.raises(ProtocolError):
            check_request(decode(line, 200_000))


@pytest.mark.skipif(sys.platform != "win32", reason="só no Windows")
def test_a_program_left_in_the_current_folder_is_not_run(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "claude-falso.exe").write_bytes(b"MZ")
    monkeypatch.setenv("NoDefaultCurrentDirectoryInExePath", "1")
    assert shutil.which("claude-falso", path=r"C:\Windows\System32") is None
    for name in ("powershell.exe", "taskkill.exe"):
        assert Path(windows_program(name)).is_file() and Path(windows_program(name)).is_absolute()


def test_nothing_waits_for_connections_from_the_network():
    """No server on a port, no way around the isolation of the web engine and no code run from text."""
    forbidden = ("QTcpServer", "QWebSocketServer", "http.server", "socketserver", "uvicorn", "remote-debugging", "--no-sandbox",
                 "DISABLE_SANDBOX", "shell=True", "os.system(", "pickle", "eval(", "verify=False", "_create_unverified_context")
    for path in (ROOT / "src").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert not [word for word in forbidden if word in text], path.name


@pytest.mark.parametrize("closed", [True, False])
def test_the_end_of_a_connection_never_ends_the_bridge_too(tmp_path, closed):
    """A timer of the connection kept the bridge alive: freed together with the socket, it deleted the same socket twice."""
    from PySide6.QtNetwork import QLocalSocket

    from pluribus.bridge.server import BridgeServer
    app = QApplication.instance() or QApplication([])

    def until(ready):
        end = time.monotonic() + 5
        while not ready() and time.monotonic() < end:
            app.processEvents()
        assert ready()

    for turn in range(5):
        name = f"pluribus-teste-{os.getpid()}-{turn}" if sys.platform == "win32" else str(tmp_path / str(turn))
        server = BridgeServer(None, name)
        assert server.start()
        client = QLocalSocket()
        client.connectToServer(name)
        until(lambda: server._sockets)
        if closed:
            server.stop()
        where = weakref.ref(server)
        server = None
        gc.collect()
        assert where() is None
        for _ in range(20):
            app.processEvents()


def test_passwords_keys_and_cards_are_noticed_and_a_code_is_not():
    from pluribus.orchestration.sensitive import SensitiveKind, find_sensitive, same_value
    # Written in pieces, so that nobody mistakes these examples for real keys.
    secrets = ("sk-" + "ant-api03-" + "aB3" * 12, "AK" + "IA" + "IOSFODNN7EXAMPLE", "gh" + "p_" + "a1B2" * 9, "sk" + "_" + "0f" * 20,
               "AI" + "za" + "Sy0" * 11 + "ab", "-----BEGIN " + "RSA PRIVATE KEY-----\nMIIE\n-----END " + "RSA PRIVATE KEY-----")
    for secret in secrets:
        (found,) = find_sensitive(f"use isto: {secret} e pronto")
        assert found.kind is SensitiveKind.SECRET and found.value == secret and secret[-4:] not in found.masked
    for text, value in (("senha: Gato2026", "Gato2026"), ("minha senha é 445566", "445566"), ('password="s3nh@forte"', "s3nh@forte"),
                        ("API_KEY=abc123def", "abc123def"), ("token: 9f8e7d6c", "9f8e7d6c")):
        assert [(f.kind, f.value) for f in find_sensitive(text)] == [(SensitiveKind.SECRET, value)], text
    assert same_value("Gato2026") != same_value("Rato2026")
    kinds = {f.kind for f in find_sensitive("cartão 4111 1111 1111 1111, outro 5555555555554444 e RG 12.345.678-9")}
    assert kinds == {SensitiveKind.CARD, SensitiveKind.RG}
    for quiet in ("senha: string", "password = input('Senha: ')", "A senha é obrigatória.", "token: str = None", 'type="password"',
                  "senha: ${SENHA}", "Senha: mínimo de 8 caracteres", "pedido 4111 1111 1111 1112", "a senha é secreta!", "tokens: 1500 de saída",
                  "sk-exemplo", "const secret = process.env.KEY", "pin: 12"):
        assert find_sensitive(quiet) == (), quiet
    began = time.perf_counter()
    assert not find_sensitive("a" * 400_000 + " senha" * 5_000) and time.perf_counter() - began < 5


def test_the_voice_button_installs_only_what_was_published(tmp_path, monkeypatch):
    from pluribus.desktop import voice
    from pluribus.desktop.neural_voice import PACKAGE as SPEAK
    versions = []
    for package in (voice.PACKAGE, SPEAK):
        arguments = voice.pip_arguments(package)
        assert {"--isolated", "--require-hashes", "--only-binary=:all:"} <= set(arguments) and "https://pypi.org/simple" in arguments
        text = Path(arguments[-1]).read_text(encoding="utf-8").replace("\\\n", " ")
        lines = [line.split() for line in text.splitlines() if line and not line.startswith("#")]
        assert lines and all("==" in line[0] and line[1:] and all(x.startswith("--hash=sha256:") for x in line[1:]) for line in lines)
        versions.append(dict(line[0].split("==") for line in lines))
    app = dict(line.split()[0].split("==") for line in (ROOT / "instalador" / "versoes.txt").read_text(encoding="utf-8").splitlines() if "==" in line)
    for name in set(versions[0]) & set(versions[1]):
        assert versions[0][name] == versions[1][name]
    for one in versions:                               # the voice never changes a library the app already uses
        assert all(app.get(name, version) == version for name, version in one.items())
    for name in voice.MODEL_FILES:
        (tmp_path / name).write_bytes(b"outro")
    with pytest.raises(ValueError):
        voice.check_model(tmp_path)


def test_the_bridge_of_the_terminals_asks_for_the_key(tmp_path):
    """Any program of the user can list the names of the pipes, so the name is not a secret."""
    from PySide6.QtNetwork import QLocalSocket

    from pluribus.bridge.protocol import encode
    from pluribus.bridge.server import BridgeServer
    app = QApplication.instance() or QApplication([])
    asked = []

    class Talk:
        def handle(self, op, message):
            asked.append(message)
            return {"ok": True}

    name = f"pluribus-teste-chave-{os.getpid()}" if sys.platform == "win32" else str(tmp_path / "p")
    server = BridgeServer(None, name, talk=Talk(), key="certa")
    assert server.start()
    for extra, accepted in (({}, False), ({"key": "errada"}, False), ({"key": 7}, False), ({"key": "\ud800"}, False), ({"key": "certa"}, True)):
        client = QLocalSocket()
        client.connectToServer(name)
        message = {"v": 1, "op": "talk_brain", "text": "", **extra}
        client.write(encode(message) if extra.get("key") != "\ud800" else b'{"v":1,"op":"talk_brain","text":"","key":"\\ud800"}\n')
        reply, end = b"", time.monotonic() + 5
        while b"\n" not in reply and time.monotonic() < end:
            app.processEvents()
            reply += bytes(client.readAll().data())
        assert (b'"ok":true' in reply) is accepted, (extra, reply)
    server.stop()
    assert asked == [{"v": 1, "op": "talk_brain", "text": ""}]           # and the key goes no further than the door
