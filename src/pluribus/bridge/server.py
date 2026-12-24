"""The app side of the bridge: a named pipe only the current Windows user can open.

Runs in the Qt event loop, so it touches the outbox (and through it the
session) from the same thread as the screen. One request per connection;
anything malformed, too large or too slow is dropped.
"""

from __future__ import annotations

import hmac
import itertools
import logging
import os
import weakref

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from pluribus.bridge.gateway import OPERATIONS as GATEWAY_OPERATIONS
from pluribus.bridge.gateway import AppGateway
from pluribus.bridge.outbox import McpOutbox
from pluribus.bridge.protocol import TALK_OPERATIONS, MAX_REQUEST_BYTES, ProtocolError, check_request, decode, encode, pipe_name

log = logging.getLogger(__name__)
READ_TIMEOUT_MS = 10_000


class BridgeServer(QObject):
    """Listening is a fact the app can state ("A extensão pode falar com o Pluribus"); nothing
    is said about Claude Desktop itself until the extension actually calls."""

    called = Signal(str)  # operation, for the screen (e.g. "take")

    def __init__(self, outbox: McpOutbox, name: str | None = None, parent: QObject | None = None,
                 gateway: AppGateway | None = None, talk=None, key: str = "") -> None:
        super().__init__(parent)
        self.outbox = outbox
        self.gateway = gateway      # 1.0: consult the memory, save to it, open a demand
        self.talk = talk            # 1.0: only the private bridge of the terminals has it (TeamTalk)
        self.key = key              # when there is one, each request must bring it
        self.name = name or pipe_name()
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.setMaxPendingConnections(4)
        self._server.newConnection.connect(self._accept)
        self._numbers = itertools.count(1)
        self._sockets: dict[int, QLocalSocket] = {}         # alive, until closed
        self._buffers: dict[int, bytearray] = {}            # still reading their request
        self._lock = None
        self.problem = ""

    @property
    def listening(self) -> bool:
        return self._server.isListening()

    def start(self) -> bool:
        if self._server.isListening():
            return True
        refused = "A ponte com o Claude Desktop não pôde ser aberta. Outro Pluribus pode estar aberto."
        # Windows lets several servers share one pipe name; a named lock keeps a single bridge (fail-closed).
        self._lock = _single_instance_lock(self.name)
        if self._lock is False or not self._server.listen(self.name):
            self._release_lock()
            self.problem = refused
            return False
        self.problem = ""
        return True

    def stop(self) -> None:
        for number in list(self._sockets):
            self._close(number, abort=True)
        self._server.close()
        self._release_lock()

    def _release_lock(self) -> None:
        if self._lock not in (None, False):
            _release(self._lock)
        self._lock = None

    # ----- connections -------------------------------------------------------------------------
    def _accept(self) -> None:
        while self._server.hasPendingConnections():
            socket, number = self._server.nextPendingConnection(), next(self._numbers)
            self._sockets[number] = socket
            self._buffers[number] = bytearray()
            # What waits for the socket keeps neither it nor this server alive. Freed by the end of the socket, the last
            # hold on the server would end the server too, and with it the same socket a second time: a crash.
            call = _weakly(self, number)
            socket.readyRead.connect(call(BridgeServer._read))
            socket.disconnected.connect(call(BridgeServer._close))
            QTimer.singleShot(READ_TIMEOUT_MS, self, call(BridgeServer._expire))

    def _expire(self, number: int) -> None:
        self._close(number, abort=True)

    def _close(self, number: int, abort: bool = False) -> None:
        """Forget the socket once; its signals are cut before Qt deletes it."""
        socket = self._sockets.pop(number, None)
        self._buffers.pop(number, None)
        if socket is None:
            return
        socket.readyRead.disconnect()
        socket.disconnected.disconnect()
        if abort:
            socket.abort()
        socket.deleteLater()

    def _read(self, number: int) -> None:
        buffer, socket = self._buffers.get(number), self._sockets.get(number)
        if buffer is None or socket is None:
            return
        buffer += bytes(socket.readAll().data())
        if len(buffer) > MAX_REQUEST_BYTES:
            self._reply(number, {"ok": False, "error": "Mensagem grande demais."})
            return
        end = buffer.find(b"\n")
        if end == -1:
            return
        line = bytes(buffer[:end])
        try:
            message = decode(line, MAX_REQUEST_BYTES)
            op = check_request(message)
            given = message.pop("key", "")
            if self.key and not (type(given) is str and hmac.compare_digest(given.encode("utf-8", "replace"), self.key.encode("utf-8"))):
                raise ProtocolError("Este pedido não veio de um terminal do Pluribus.")
        except ProtocolError as error:
            self._reply(number, {"ok": False, "error": str(error)})
            return
        response = self.handle(op, message)
        self._reply(number, response)
        self.called.emit(op)

    def handle(self, op: str, message: dict) -> dict:
        if op in TALK_OPERATIONS:
            return self.talk.handle(op, message) if self.talk is not None else \
                {"ok": False, "error": "Esta operação não está disponível aqui."}
        if op not in GATEWAY_OPERATIONS:
            return self.outbox.handle(op, message)
        if self.gateway is None:
            return {"ok": False, "error": "Esta operação não está disponível no Pluribus agora."}
        try:
            return self.gateway.handle(op, message)
        except Exception:      # a failure here must not take the app or the bridge down
            log.exception("Falha ao atender a extensão (%s)", op)
            return {"ok": False, "error": "O Pluribus não conseguiu fazer isso agora."}

    def _reply(self, number: int, response: dict) -> None:
        self._buffers.pop(number, None)  # one request per connection
        socket = self._sockets.get(number)
        if socket is None:               # it left while the answer was being made
            return
        socket.write(encode(response))
        socket.flush()
        socket.disconnectFromServer()  # waits for the pending bytes; "disconnected" then closes it


def _weakly(server: BridgeServer, number: int):
    """For a method, a slot that calls it on this connection while the server exists."""
    where = weakref.ref(server)

    def for_method(method):
        def slot() -> None:
            alive = where()
            if alive is not None:
                method(alive, number)
        return slot
    return for_method


def _single_instance_lock(name: str):
    """A named Windows mutex: the handle, or False when another bridge already holds the name."""
    if os.name != "nt":
        return None
    import ctypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel32.CreateMutexW(None, False, "Local\\" + name)
    if not handle:
        return False
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(ctypes.c_void_p(handle))
        return False
    return handle


def _release(handle) -> None:
    import ctypes
    ctypes.WinDLL("kernel32").CloseHandle(ctypes.c_void_p(handle))
