"""What Claude Desktop may ask of the open app besides the approved requests (1.0).

- consult: passages of the memory for a question, from FREE areas only. Files in areas "Com
  confirmação" are not named: the answer only says that there is more to confirm in Pluribus. Areas that never leave the PC are not read.
- keep: proposes a text for the memory; it is saved only when the user accepts it in Pluribus.
- demand: opens a demand in Pluribus. It never replaces one in progress.

Works only while the user chose the extension in Configurações (the bridge is closed otherwise).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

OPERATIONS = ("consult", "keep", "demand")
MAX_QUERY_CHARS = 2_000


@dataclass
class AppGateway:
    consult: Callable[[str], tuple[str, bool]]               # question -> (passages, more waits for the user)
    keep: Callable[[str, str, str], tuple[bool, str]]        # text, title, area -> (saved, message)
    demand: Callable[[str], tuple[bool, str]]                # text -> (started, message)

    def handle(self, op: str, message: dict) -> dict:
        if op == "consult":
            question = message["text"].strip()[:MAX_QUERY_CHARS]
            if not question:
                return {"ok": False, "error": "Diga o que procurar no cérebro."}
            passages, more = self.consult(question)
            note = (" Há arquivos sobre isso em áreas que pedem a confirmação do usuário; ele pode liberá-los "
                    "perguntando no assistente do Pluribus.") if more else ""
            if not passages:
                return {"ok": True, "text": "Nada sobre isso nas áreas livres do cérebro." + note}
            return {"ok": True, "text": passages + ("\n\n" + note.strip() if note else "")}
        if op == "keep":
            done, text = self.keep(message["text"], message.get("title", ""), message.get("area", ""))
        else:
            done, text = self.demand(message["text"])
        return {"ok": True, "message": text} if done else {"ok": False, "error": text}
