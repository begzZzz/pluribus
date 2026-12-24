"""0.7b: the MCP server of the Claude Desktop extension, tested with real MCP clients."""
import base64
import os
import sys
import threading
import time
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import anyio  # noqa: E402
from mcp import ClientSession  # noqa: E402
from mcp.client.stdio import StdioServerParameters, stdio_client  # noqa: E402
from mcp.shared.memory import create_connected_server_and_client_session  # noqa: E402
from PySide6.QtCore import QCoreApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pluribus.bridge import McpOutbox, OutboxItem, pipe_name  # noqa: E402
from pluribus.bridge.client import NOT_RUNNING, BridgeUnavailable  # noqa: E402
from pluribus.bridge.server import BridgeServer  # noqa: E402
from pluribus.mcp_extension.server import PIPE_ENV, build_server  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"imagem"


class FakeClient:
    """Stands in for the bridge: answers like the app would."""

    def __init__(self, outbox=None, down=False):
        self.outbox = outbox
        self.down = down

    def _call(self, op, **fields):
        if self.down:
            raise BridgeUnavailable(NOT_RUNNING)
        return self.outbox.handle(op, fields)

    def status(self):
        return self._call("status")

    def take(self):
        return self._call("take")

    def answer(self, package_id, text):
        return self._call("answer", package_id=package_id, text=text)


def _outbox(answers=None, images=()):
    outbox = McpOutbox(on_answer=lambda item, text: (answers if answers is not None else []).append(text))
    outbox.offer(OutboxItem("p4", "claude", "Claude", "Etapa 2: Legenda", "Escreva a legenda <<< x >>>.", images))
    return outbox


def _run(server, work):
    async def main():
        async with create_connected_server_and_client_session(server) as client:
            return await work(client)
    return anyio.run(main)


def test_the_tools_and_what_each_one_says_it_does():
    async def work(client):
        return await client.list_tools()
    tools = {tool.name: tool for tool in _run(build_server(lambda: FakeClient(_outbox())), work).tools}
    assert sorted(tools) == ["pluribus_consultar_cerebro", "pluribus_criar_demanda", "pluribus_pedido",
                             "pluribus_responder", "pluribus_salvar_no_cerebro"]
    assert set(tools["pluribus_responder"].inputSchema["required"]) == {"package_id", "resposta"}
    assert set(tools["pluribus_salvar_no_cerebro"].inputSchema["required"]) == {"texto", "titulo"}
    assert all(tool.annotations.openWorldHint is False for tool in tools.values())
    assert [name for name, tool in tools.items() if tool.annotations.readOnlyHint] == [
        "pluribus_pedido", "pluribus_consultar_cerebro"]


def test_take_and_answer_through_the_tools():
    answers = []
    outbox = _outbox(answers, images=(("imagem da etapa 1", PNG),))

    async def work(client):
        taken = await client.call_tool("pluribus_pedido", {})
        done = await client.call_tool("pluribus_responder", {"package_id": "p4", "resposta": '{"entrega": "L"}'})
        again = await client.call_tool("pluribus_pedido", {})
        return taken, done, again
    taken, done, again = _run(build_server(lambda: FakeClient(outbox)), work)
    assert not taken.isError
    text = taken.content[0].text
    assert "Pedido p4: Etapa 2: Legenda" in text and 'package_id="p4"' in text and "1 imagem(ns)" in text
    image = taken.content[2]
    assert image.type == "image" and base64.b64decode(image.data) == PNG and image.mimeType == "image/png"
    assert not done.isError and answers == ['{"entrega": "L"}']
    assert again.isError and "Aprove o pedido no Pluribus" in again.content[0].text


def test_wrong_request_and_closed_app_are_tool_errors_with_a_clear_message():
    async def wrong(client):
        await client.call_tool("pluribus_pedido", {})
        return await client.call_tool("pluribus_responder", {"package_id": "p99", "resposta": "x"})
    result = _run(build_server(lambda: FakeClient(_outbox())), wrong)
    assert result.isError and "não está mais aberto" in result.content[0].text

    async def closed(client):
        return await client.call_tool("pluribus_pedido", {})
    result = _run(build_server(lambda: FakeClient(down=True)), closed)
    assert result.isError and result.content[0].text.endswith(NOT_RUNNING)  # the SDK adds "Error executing tool"


def test_extension_process_over_stdio_and_the_real_bridge():
    """The whole path: Claude Desktop starts `python -m pluribus.mcp_extension` (stdio)."""
    app = QApplication.instance() or QApplication([])
    answers = []
    outbox = _outbox(answers)
    name = f"{pipe_name()}-teste-{uuid.uuid4().hex[:8]}"
    bridge = BridgeServer(outbox, name=name)
    assert bridge.start(), bridge.problem
    params = StdioServerParameters(command=sys.executable, args=["-m", "pluribus.mcp_extension"],
                                   env={**os.environ, PIPE_ENV: name, "PYTHONDONTWRITEBYTECODE": "1"})
    result = {}

    async def client_side():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                taken = await session.call_tool("pluribus_pedido", {})
                done = await session.call_tool("pluribus_responder",
                                               {"package_id": "p4", "resposta": "resposta pelo Claude Desktop"})
                return tools, taken, done

    def run():
        try:
            result["value"] = anyio.run(client_side)
        except BaseException as error:  # noqa: BLE001
            result["error"] = error
    thread = threading.Thread(target=run)
    thread.start()
    deadline = time.monotonic() + 60
    while thread.is_alive() and time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.005)
    thread.join(1)
    bridge.stop()
    app.processEvents()
    assert "error" not in result, repr(result.get("error"))
    tools, taken, done = result["value"]
    assert len(tools.tools) == 5 and not taken.isError and not done.isError
    assert "Escreva a legenda" in taken.content[0].text
    assert answers == ["resposta pelo Claude Desktop"] and outbox.item is None
