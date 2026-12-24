"""0.7a: the local bridge between the app and the Claude Desktop extension."""
import base64
import getpass
import os
import threading
import time
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QCoreApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pluribus.bridge import McpOutbox, OutboxError, OutboxItem, pipe_name  # noqa: E402
from pluribus.bridge.client import NOT_RUNNING, BridgeClient, BridgeUnavailable  # noqa: E402
from pluribus.bridge.protocol import ProtocolError, check_request, decode  # noqa: E402
from pluribus.bridge.server import BridgeServer  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"imagem"


def _app():
    return QApplication.instance() or QApplication([])


def _item(package_id="p7", platform_id="claude", images=()):
    return OutboxItem(package_id, platform_id, "Claude", "Etapa 2: Legenda", "Escreva a legenda.", images)


# ----- outbox ---------------------------------------------------------------------------------

def test_outbox_hands_over_only_what_was_offered():
    taken, answers = [], []
    outbox = McpOutbox(on_taken=taken.append, on_answer=lambda item, text: answers.append((item.package_id, text)))
    assert outbox.status()["pending"] is False
    assert outbox.handle("take", {})["ok"] is False
    with pytest.raises(OutboxError):
        outbox.offer(_item(platform_id="chatgpt"))  # only Claude Desktop has a local extension
    outbox.offer(_item(images=(("imagem da etapa 1", PNG),)))
    assert outbox.handle("answer", {"package_id": "p7", "text": "x"})["ok"] is False  # take first
    first = outbox.take()
    again = outbox.take()  # taking twice is harmless
    assert first == again and len(taken) == 1
    assert base64.b64decode(first["images"][0]["png_base64"]) == PNG and first["text"] == "Escreva a legenda."
    assert outbox.handle("answer", {"package_id": "p1", "text": "x"})["ok"] is False  # another request
    assert outbox.handle("answer", {"package_id": "p7", "text": "  "})["ok"] is False
    assert outbox.answer("p7", '{"entrega": "Legenda"}')["ok"] and answers == [("p7", '{"entrega": "Legenda"}')]
    assert outbox.item is None and outbox.handle("answer", {"package_id": "p7", "text": "de novo"})["ok"] is False


def test_refused_answer_keeps_the_request_open_and_next_offer_survives():
    def refuse(item, text):
        raise OutboxError("Este pacote já foi respondido.")
    outbox = McpOutbox(on_answer=refuse)
    outbox.offer(_item())
    outbox.take()
    assert outbox.handle("answer", {"package_id": "p7", "text": "x"}) == {"ok": False,
                                                                          "error": "Este pacote já foi respondido."}
    assert outbox.item.package_id == "p7" and outbox.taken

    chained = McpOutbox()
    chained.on_answer = lambda item, text: chained.offer(_item("p8"))  # the app moves to the next request
    chained.offer(_item())
    chained.take()
    chained.answer("p7", "ok")
    assert chained.item.package_id == "p8" and not chained.taken


def test_withdraw_closes_the_request():
    outbox = McpOutbox()
    outbox.offer(_item())
    outbox.withdraw()
    assert outbox.status()["pending"] is False


# ----- protocol -------------------------------------------------------------------------------

def test_pipe_name_is_stable_and_carries_no_personal_data():
    name = pipe_name()
    assert name == pipe_name() and name.startswith("pluribus-bridge-") and len(name) == 32
    assert getpass.getuser().casefold() not in name.casefold()


def test_requests_outside_the_protocol_are_refused():
    with pytest.raises(ProtocolError):
        check_request({"v": 99, "op": "status"})
    with pytest.raises(ProtocolError):
        check_request({"v": 1, "op": "read_memory"})  # there is no such operation
    with pytest.raises(ProtocolError):
        check_request({"v": 1, "op": "answer", "package_id": "p1"})
    with pytest.raises(ProtocolError):
        decode(b"x" * 11, 10)
    with pytest.raises(ProtocolError):
        decode(b"[1, 2]", 100)


# ----- the real named pipe ----------------------------------------------------------------------

def _serve(outbox, work, name):
    """Run the server in the Qt loop while `work` (the extension side) runs in a thread."""
    _app()
    server = BridgeServer(outbox, name=name)
    assert server.start(), server.problem
    result = {}

    def run():
        try:
            result["value"] = work(BridgeClient(name, timeout_s=10))
        except Exception as error:  # noqa: BLE001 - reported by the test
            result["error"] = error
    thread = threading.Thread(target=run)
    thread.start()
    deadline = time.monotonic() + 20
    while thread.is_alive() and time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.005)
    thread.join(1)
    server.stop()
    QCoreApplication.processEvents()  # let Qt delete the closed connections while the server exists
    if "error" in result:
        raise result["error"]
    return result["value"]


def _name():
    return f"{pipe_name()}-teste-{uuid.uuid4().hex[:8]}"


def test_round_trip_over_the_named_pipe():
    answers = []
    outbox = McpOutbox(on_answer=lambda item, text: answers.append(text))
    outbox.offer(_item(images=(("imagem da etapa 1", PNG),)))

    def extension(client):
        status = client.status()
        taken = client.take()
        done = client.answer(taken["package_id"], "Resposta com acentuação e emoji 🚀")
        return status, taken, done, client.status()
    status, taken, done, after = _serve(outbox, extension, _name())
    assert status["pending"] and taken["title"] == "Etapa 2: Legenda"
    assert base64.b64decode(taken["images"][0]["png_base64"]) == PNG
    assert done["ok"] and answers == ["Resposta com acentuação e emoji 🚀"] and after["pending"] is False


def test_garbage_on_the_pipe_gets_an_error_and_nothing_happens():
    outbox = McpOutbox(on_answer=lambda item, text: pytest.fail("no answer expected"))
    outbox.offer(_item())

    def extension(client):
        with open(client.path, "r+b", buffering=0) as pipe:
            pipe.write(b"isto nao e json\n")
            return pipe.read(4096)
    reply = _serve(outbox, extension, _name())
    assert b'"ok":false' in reply and outbox.item is not None and not outbox.taken


def test_extension_in_another_process_takes_and_answers():
    import json
    import subprocess
    import sys
    answers = []
    outbox = McpOutbox(on_answer=lambda item, text: answers.append(text))
    outbox.offer(_item())
    name = _name()
    script = ("import json, sys; from pluribus.bridge.client import BridgeClient; c = BridgeClient(sys.argv[1]); "
              "t = c.take(); print(json.dumps(c.answer(t['package_id'], 'de outro processo')))")

    def extension(client):
        done = subprocess.run([sys.executable, "-c", script, name], capture_output=True, text=True,
                              encoding="utf-8", timeout=30)
        return done
    done = _serve(outbox, extension, name)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["ok"] and answers == ["de outro processo"]


def test_without_the_app_the_extension_says_so():
    with pytest.raises(BridgeUnavailable) as error:
        BridgeClient(_name(), timeout_s=1).status()
    assert str(error.value) == NOT_RUNNING


def test_a_second_bridge_with_the_same_name_is_refused():
    _app()
    name = _name()
    first = BridgeServer(McpOutbox(), name=name)
    second = BridgeServer(McpOutbox(), name=name)
    try:
        assert first.start()
        assert not second.start() and "Outro Pluribus" in second.problem
    finally:
        first.stop()
        second.stop()
