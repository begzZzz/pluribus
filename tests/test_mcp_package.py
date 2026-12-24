"""0.7d: the .mcpb file for Claude Desktop, and the extension started the way Claude Desktop starts it."""
import json
import os
import sys
import threading
import time
import uuid
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import anyio  # noqa: E402
import pytest  # noqa: E402
from mcp import ClientSession  # noqa: E402
from mcp.client.stdio import StdioServerParameters, stdio_client  # noqa: E402
from PySide6.QtCore import QCoreApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pluribus.bridge import McpOutbox, OutboxItem, pipe_name  # noqa: E402
from pluribus.bridge.server import BridgeServer  # noqa: E402
from pluribus.mcp_extension.package import (  # noqa: E402
    ENTRY_POINT, FILE_STEM, PackageError, build_mcpb, console_python, manifest,
)
from pluribus.mcp_extension.server import PIPE_ENV  # noqa: E402


def _read(path):
    with zipfile.ZipFile(path) as archive:
        return archive.namelist(), json.loads(archive.read("manifest.json")), archive.read(ENTRY_POINT).decode()


def test_the_file_has_only_the_manifest_and_the_entry_point(tmp_path):
    path = build_mcpb(tmp_path)
    assert path.name == f"{FILE_STEM}.mcpb"
    names, data, entry = _read(path)
    assert sorted(names) == ["manifest.json", ENTRY_POINT]
    for field in ("manifest_version", "name", "version", "description", "author", "server"):
        assert data[field]
    assert data["manifest_version"] == "0.3" and data["author"] == {"name": "begzzZ"}
    server = data["server"]
    assert server["type"] == "python" and server["entry_point"] == ENTRY_POINT
    assert server["mcp_config"]["args"] == ["${__dirname}/" + ENTRY_POINT]
    assert Path(server["mcp_config"]["command"]).name.lower() == "python.exe"
    assert [tool["name"] for tool in data["tools"]] == [
        "pluribus_pedido", "pluribus_responder", "pluribus_consultar_cerebro", "pluribus_salvar_no_cerebro", "pluribus_criar_demanda"]
    assert data["compatibility"]["platforms"] == ["win32"]
    assert "from pluribus.mcp_extension.server import main" in entry


def test_never_overwrites_and_refuses_a_missing_folder(tmp_path):
    first = build_mcpb(tmp_path)
    second = build_mcpb(tmp_path)
    assert first != second and second.name == f"{FILE_STEM} (2).mcpb" and first.exists()
    with pytest.raises(PackageError):
        build_mcpb(tmp_path / "nao-existe")


def test_a_python_without_the_extension_is_refused_and_nothing_is_written(tmp_path):
    with pytest.raises(PackageError):
        build_mcpb(tmp_path, python=tmp_path / "python.exe")
    assert list(tmp_path.iterdir()) == []


def test_pythonw_is_swapped_for_the_console_python():
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    if pythonw.exists():
        assert console_python(str(pythonw)).name.lower() == "python.exe"
    assert console_python(sys.executable) == Path(sys.executable)


def test_manifest_carries_no_memory_or_personal_data():
    text = json.dumps(manifest(Path("C:/py/python.exe"), Path("C:/src")), ensure_ascii=False)
    assert "Cerebro" not in text and "memory_path" not in text


def test_extension_from_the_file_runs_like_in_claude_desktop(tmp_path):
    """Unpack the .mcpb and start it exactly as its manifest says (${__dirname} replaced)."""
    app = QApplication.instance() or QApplication([])
    path = build_mcpb(tmp_path)
    unpacked = tmp_path / "instalada"
    with zipfile.ZipFile(path) as archive:
        archive.extractall(unpacked)
    config = json.loads((unpacked / "manifest.json").read_text(encoding="utf-8"))["server"]["mcp_config"]
    args = [arg.replace("${__dirname}", str(unpacked)) for arg in config["args"]]
    name = f"{pipe_name()}-teste-{uuid.uuid4().hex[:8]}"
    answers = []
    outbox = McpOutbox(on_answer=lambda item, text: answers.append(text))
    outbox.offer(OutboxItem("p1", "claude", "Claude", "Pedido de plano ao CEO", "Planeje o post.", ()))
    bridge = BridgeServer(outbox, name=name)
    assert bridge.start(), bridge.problem
    env = {**os.environ, **config["env"], PIPE_ENV: name}
    params = StdioServerParameters(command=config["command"], args=args, env=env)
    result = {}

    async def claude_desktop():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                taken = await session.call_tool("pluribus_pedido", {})
                done = await session.call_tool("pluribus_responder", {"package_id": "p1", "resposta": "plano"})
                return taken, done

    def run():
        try:
            result["value"] = anyio.run(claude_desktop)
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
    taken, done = result["value"]
    assert "Planeje o post." in taken.content[0].text and not done.isError and answers == ["plano"]


def test_settings_button_reports_the_file(tmp_path):
    from test_flow_screen import _window
    window, _ = _window(tmp_path)
    folder = tmp_path / "saida"
    folder.mkdir()
    window._make_extension(str(folder))
    assert (folder / f"{FILE_STEM}.mcpb").exists()
    assert "Extensão gerada" in window.extension_file_label.text()
    window._make_extension(str(tmp_path / "nao-existe"))
    assert "pasta que exista" in window.extension_file_label.text()
    window.close()
