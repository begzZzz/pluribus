"""What the extension may see: at most one request, approved and released by the user.

The outbox knows nothing about sessions or memory. The app puts a released
request in it (offer), the extension takes it and answers it, and the app gets
the answer through a callback. Nothing else can be read through the bridge.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from typing import Callable

from pluribus.orchestration.plan import MAX_RESPONSE_CHARS


class OutboxError(RuntimeError):
    """Message for the IA (and the user) when an operation is not possible now."""


@dataclass(frozen=True)
class OutboxItem:
    package_id: str
    platform_id: str
    ia_name: str
    title: str
    text: str
    images: tuple[tuple[str, bytes], ...] = ()  # (label, PNG)


@dataclass
class McpOutbox:
    platform_id: str = "claude"  # local MCP is only offered for Claude Desktop (0.4d map)
    on_taken: Callable[[OutboxItem], None] = lambda item: None
    on_answer: Callable[[OutboxItem, str], None] = lambda item, text: None
    _item: OutboxItem | None = field(default=None, init=False)
    _taken: bool = field(default=False, init=False)

    @property
    def item(self) -> OutboxItem | None:
        return self._item

    @property
    def taken(self) -> bool:
        return self._taken

    def offer(self, item: OutboxItem) -> None:
        if item.platform_id != self.platform_id:
            raise OutboxError("Este pedido não é para o Claude Desktop.")
        self._item = item
        self._taken = False

    def withdraw(self) -> None:
        """The user cancelled, reset or moved on: the request is no longer available."""
        self._item = None
        self._taken = False

    # ----- operations of the extension ------------------------------------------------------
    def status(self) -> dict:
        if self._item is None:
            return {"ok": True, "pending": False,
                    "message": "Nenhum pedido liberado agora. Aprove o pedido no Pluribus e peça de novo."}
        return {"ok": True, "pending": True, "title": self._item.title, "taken": self._taken}

    def take(self) -> dict:
        item = self._item
        if item is None:
            raise OutboxError("Nenhum pedido liberado agora. Aprove o pedido no Pluribus e peça de novo.")
        first = not self._taken
        self._taken = True
        if first:
            self.on_taken(item)
        return {"ok": True, "package_id": item.package_id, "title": item.title, "text": item.text,
                "images": [{"label": label, "png_base64": base64.b64encode(png).decode("ascii")}
                           for label, png in item.images]}

    def answer(self, package_id: str, text: str) -> dict:
        item = self._item
        if item is None or package_id != item.package_id:
            raise OutboxError("Este pedido não está mais aberto no Pluribus. Peça o pedido atual de novo.")
        if not self._taken:
            raise OutboxError("Pegue o pedido antes de responder.")
        if not text.strip():
            raise OutboxError("A resposta está vazia.")
        if len(text) > MAX_RESPONSE_CHARS:
            raise OutboxError("A resposta é grande demais.")
        # Cleared first: the app may offer the next request from inside the callback.
        self._item = None
        self._taken = False
        try:
            self.on_answer(item, text)
        except OutboxError:
            if self._item is None:  # refused by the app: the request stays open
                self._item, self._taken = item, True
            raise
        return {"ok": True, "message": "Resposta entregue ao Pluribus. Confira lá o próximo passo."}

    def handle(self, op: str, message: dict) -> dict:
        try:
            if op == "status":
                return self.status()
            if op == "take":
                return self.take()
            return self.answer(message["package_id"], message["text"])
        except OutboxError as error:
            return {"ok": False, "error": str(error)}
