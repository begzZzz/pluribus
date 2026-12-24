"""Wire format of the bridge: one JSON request line, one JSON response line, then the pipe closes.

Requests:  {"v": 1, "op": "status"} | {"v": 1, "op": "take"}
           | {"v": 1, "op": "answer", "package_id": "...", "text": "..."}
           | {"v": 1, "op": "consult" | "demand", "text": "..."}                    (1.0)
           | {"v": 1, "op": "keep", "text": "...", "title": "...", "area": "..."}   (1.0)
           | {"v": 1, "op": "talk", "to": "...", "from": "...", "text": "..."}     (1.0, terminals)
           | {"v": 1, "op": "talk_result", "id": "..."}                            (1.0, terminals)
           | {"v": 1, "op": "talk_demand", "from": "...", "text": "..."}          (1.0, terminals)
           | {"v": 1, "op": "talk_image", "from": "...", "text": "..."}           (1.0, terminals)
           | {"v": 1, "op": "talk_brain" | "talk_read" | "talk_keep", "from": "...", "text": "..."}   (1.0, terminals)
           | {"v": 1, "op": "talk_run", "text": "path"}                            (1.0, terminals)
Responses: {"ok": true, ...} | {"ok": false, "error": "message for the user"}
"""

from __future__ import annotations

import getpass
import hashlib
import json
import os

PROTOCOL_VERSION = 1
MAX_REQUEST_BYTES = 2_000_000          # an answer is at most 200k characters
MAX_RESPONSE_BYTES = 64 * 1024 * 1024  # a request with a few PNG images
TALK_OPERATIONS = ("talk", "talk_result", "talk_demand", "talk_run", "talk_image",
                   "talk_brain", "talk_read", "talk_keep")      # only in the bridge of the terminals
OPERATIONS = ("status", "take", "answer", "consult", "keep", "demand", *TALK_OPERATIONS)


class ProtocolError(ValueError):
    """A message that does not follow the protocol (refused, never guessed)."""


def pipe_name() -> str:
    """Same name for the app and the extension of one Windows user; no personal data in it.

    No file is used to find the pipe: programs started by Store apps (Claude Desktop is one)
    may see a private copy of %APPDATA%, so a file written there could be invisible to them."""
    user = f"{os.environ.get('USERDOMAIN', '')}\\{getpass.getuser()}".casefold()
    return "pluribus-bridge-" + hashlib.sha256(user.encode("utf-8")).hexdigest()[:16]


def encode(message: dict) -> bytes:
    return json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"


def decode(line: bytes, limit: int) -> dict:
    if len(line) > limit:
        raise ProtocolError("Mensagem grande demais.")
    try:
        value = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise ProtocolError("Mensagem ilegível.") from None
    if type(value) is not dict:
        raise ProtocolError("Mensagem ilegível.")
    return value


def check_request(message: dict) -> str:
    """Returns the operation; anything unexpected is refused."""
    if message.get("v") != PROTOCOL_VERSION:
        raise ProtocolError("Versão da extensão diferente da do Pluribus. Gere a extensão de novo no Pluribus.")
    op = message.get("op")
    if op not in OPERATIONS:
        raise ProtocolError("Operação desconhecida.")
    if op == "answer" and (type(message.get("package_id")) is not str or type(message.get("text")) is not str):
        raise ProtocolError("Resposta incompleta.")
    if op in ("consult", "keep", "demand") and any(
            type(message.get(key, "")) is not str for key in ("text", "title", "area")) or (
            op in ("consult", "keep", "demand") and not message.get("text")):
        raise ProtocolError("Pedido incompleto.")
    if op in TALK_OPERATIONS and any(
            type(message.get(key, "")) is not str for key in ("to", "from", "text", "id", "image")):
        raise ProtocolError("Pedido incompleto.")
    return op
