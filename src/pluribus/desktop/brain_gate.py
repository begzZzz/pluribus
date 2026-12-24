"""Writing to the brain asked by an IA (1.0): nothing is saved before the user says so.

Reading may be open; writing never is. An IA outside the buttons of Pluribus (Claude Desktop, a
terminal) can only propose a text. The user sees who asks, the whole text and where it goes.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Callable

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QMessageBox

from pluribus.memory.keeper import KeeperError, Suggestion
from pluribus.orchestration.sensitive import find_sensitive

log = logging.getLogger(__name__)
MAX_TEXT = 20_000
MAX_WAITING, MAX_PER_SESSION = 5, 40
_SHOWN = 1_200
_HIDDEN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b\u200e\u200f\u202a-\u202e\u2060-\u2069\ufeff]")    # what the user could not see


class WriteRequests(QObject):
    saved = Signal(str, str, str)       # path, reason, save id

    def __init__(self, keeper: Callable, ask: Callable, clock: Callable[[], datetime] = datetime.now, parent=None) -> None:
        """`ask(source, plan, warning, answer)` shows the request; `answer(True or False)` is the user's click."""
        super().__init__(parent)
        self._keeper, self._ask, self._clock = keeper, ask, clock
        self._waiting = self._asked = 0

    def submit(self, text: str, source: str, title: str = "", area: str = "",
               settled: Callable[[bool, str], None] = lambda _saved, _said: None) -> tuple[bool, str]:
        """(True, where it would go) when the user is being asked; (False, why not) otherwise."""
        text = _HIDDEN.sub("", text).strip()
        if not text:
            return False, "Escreva o que deve ser guardado."
        if len(text) > MAX_TEXT:
            return False, "O texto é longo demais para guardar de uma vez."
        if self._waiting >= MAX_WAITING:
            return False, "Já há pedidos demais esperando o usuário."
        if self._asked >= MAX_PER_SESSION:
            return False, "Limite de pedidos desta sessão atingido."
        try:
            keeper, when = self._keeper(), self._clock()
            suggestion = Suggestion(title.strip()[:90], area) if title.strip() or area else None
            plan = keeper.plan(text, source, when, suggestion)
        except KeeperError as error:
            return False, str(error)
        except (OSError, ValueError):
            log.exception("Pedido de gravação não preparado")
            return False, "Não foi possível preparar a gravação."
        self._waiting += 1
        self._asked += 1
        done = []

        def answer(accepted: bool) -> None:
            if done:
                return
            done.append(True)
            self._waiting -= 1
            if not accepted:
                settled(False, "o usuário preferiu não salvar")
                return
            try:
                result = keeper.save(plan, when, True)       # the warning, if any, was in front of the user
            except (KeeperError, PermissionError, OSError, ValueError) as error:
                log.exception("Falha ao salvar no cérebro")
                settled(False, str(error) if isinstance(error, KeeperError) else "não foi possível salvar no cérebro")
                return
            settled(True, f"Salvo em {result.path}. {result.reason}")
            self.saved.emit(result.path, result.reason, result.save_id)
        kinds = ", ".join(dict.fromkeys(finding.kind.value for finding in find_sensitive(plan.body)))
        self._ask(source, plan, f"O texto parece ter dados sensíveis ({kinds})." if kinds else "", answer)
        return True, plan.path


def write_dialog(parent, source: str, plan, warning: str, answer: Callable[[bool], None]) -> QMessageBox:
    """Not modal: the user can look at the rest of the app before deciding. Closing it is a no."""
    where = f"Vai para um documento novo: {plan.path}" if plan.creates else f"Entra no fim de: {plan.path}"
    body = plan.body.strip()
    box = QMessageBox(QMessageBox.Icon.Question, "Salvar no cérebro?", f"{source} quer guardar um texto no seu cérebro.", parent=parent)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setInformativeText("\n\n".join(filter(None, (
        where + ".", warning, body[:_SHOWN] + ("… (o texto inteiro está em Mostrar detalhes)" if len(body) > _SHOWN else "")))))
    if len(body) > _SHOWN:
        box.setDetailedText(body)
    save = box.addButton("Salvar no cérebro", QMessageBox.ButtonRole.AcceptRole)
    refuse = box.addButton("Não salvar", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(refuse)
    box.setEscapeButton(refuse)
    box.setWindowModality(Qt.WindowModality.NonModal)
    box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    box.finished.connect(lambda _code: answer(box.clickedButton() is save))
    box.show()
    return box
