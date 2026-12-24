"""The extension side of the bridge: plain Python, no Qt (it runs inside Claude Desktop's process tree)."""

from __future__ import annotations

import os
import socket
import tempfile
import time

from pluribus.bridge.protocol import (
    MAX_RESPONSE_BYTES, PROTOCOL_VERSION, ProtocolError, decode, encode, pipe_name,
)

NOT_RUNNING = "O Pluribus não está aberto neste PC. Abra o Pluribus e tente de novo."
CONNECT_ATTEMPTS = 5


class BridgeUnavailable(RuntimeError):
    pass


class BridgeClient:
    def __init__(self, name: str | None = None, timeout_s: float = 15.0, key: str = "") -> None:
        self.key = key
        self.path = r"\\.\pipe" + "\\" + (name or pipe_name())
        self.timeout_s = timeout_s

    def _open(self):
        for attempt in range(CONNECT_ATTEMPTS):
            try:
                if os.name != "nt":      # development: Qt's local server is a Unix socket there
                    connection = socket.socket(socket.AF_UNIX)
                    connection.connect(os.path.join(tempfile.gettempdir(), self.path.rsplit("\\", 1)[-1]))
                    return connection.makefile("rwb", buffering=0)
                return open(self.path, "r+b", buffering=0)
            except FileNotFoundError:
                raise BridgeUnavailable(NOT_RUNNING) from None
            except OSError:
                time.sleep(0.1 * (attempt + 1))  # busy: another request is being served
        raise BridgeUnavailable("O Pluribus está ocupado. Tente de novo em instantes.")

    def request(self, op: str, **fields) -> dict:
        message = {"v": PROTOCOL_VERSION, "op": op, **fields, **({"key": self.key} if self.key else {})}
        pipe = self._open()
        try:
            pipe.write(encode(message))
            received = bytearray()
            deadline = time.monotonic() + self.timeout_s
            while b"\n" not in received:
                if time.monotonic() > deadline:
                    raise BridgeUnavailable("O Pluribus não respondeu a tempo.")
                try:
                    chunk = pipe.read(65536)
                except (BrokenPipeError, OSError):
                    break
                if not chunk:
                    break
                received += chunk
                if len(received) > MAX_RESPONSE_BYTES:
                    raise BridgeUnavailable("Resposta grande demais do Pluribus.")
        finally:
            pipe.close()
        end = received.find(b"\n")
        if end == -1:
            raise BridgeUnavailable("A conexão com o Pluribus foi interrompida.")
        try:
            return decode(bytes(received[:end]), MAX_RESPONSE_BYTES)
        except ProtocolError as error:
            raise BridgeUnavailable(str(error)) from None

    def status(self) -> dict:
        return self.request("status")

    def take(self) -> dict:
        return self.request("take")

    def consult(self, text: str) -> dict:
        return self.request("consult", text=text)

    def keep(self, text: str, title: str, area: str) -> dict:
        return self.request("keep", text=text, title=title, area=area)

    def demand(self, text: str) -> dict:
        return self.request("demand", text=text)

    def answer(self, package_id: str, text: str) -> dict:
        return self.request("answer", package_id=package_id, text=text)
