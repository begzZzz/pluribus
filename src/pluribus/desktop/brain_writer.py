""""Salvar no cérebro" for every screen (1.0): asks an IA where the text belongs, saves, tells, undoes."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Callable, Mapping

from PySide6.QtCore import QObject, Signal

from pluribus.memory import MemoryService
from pluribus.memory.keeper import (
    BrainKeeper, KeeperError, NeedsAcknowledgement, Suggestion, classification_prompt, parse_suggestion,
)
from pluribus.orchestration.brain import AreaLevel, build_brain_index
from pluribus.orchestration.sensitive import find_sensitive

log = logging.getLogger(__name__)


class BrainWriter(QObject):
    """One save at a time. The classification by an IA is a help: without it, the local one decides."""
    busyChanged = Signal(bool)
    saved = Signal(str, str, str)        # memory path, reason, save id ("" when nothing had to change)
    refused = Signal(str, bool)          # message, True when a second click would save it anyway

    def __init__(self, keeper: Callable[[], BrainKeeper], memory: Callable[[], MemoryService],
                 levels: Callable[[], Mapping[str, AreaLevel]], ai, clock: Callable[[], datetime] = datetime.now,
                 parent=None) -> None:
        super().__init__(parent)
        self._keeper, self._memory, self._levels, self._ai, self._clock = keeper, memory, levels, ai, clock
        self._request = None
        self._warned = ""

    @property
    def busy(self) -> bool:
        return self._request is not None

    def keep(self, content: str, origin: str, local: bool = False) -> None:
        """`local`: text that no IA has seen (the user's own notes) is not sent to one just to be filed."""
        if self.busy:
            return
        content = (content or "").strip()
        if not self._memory().configured:
            self.refused.emit("Escolha a pasta da memória antes de salvar.", False)
            return
        acknowledged = bool(content) and self._warned == content
        if find_sensitive(content) and not acknowledged:
            self._warned = content
            self.refused.emit(str(NeedsAcknowledgement(find_sensitive(content))), True)
            return
        self._warned = ""
        index = build_brain_index(self._memory(), self._levels())
        platform = self._ai.choose("analisar") if not local and self._ai is not None and index.shareable() and content else None
        # Text with sensitive data is classified here, on this PC: it does not go to an IA for that.
        if platform is None or acknowledged:
            self._save(content, origin, None, acknowledged)
            return
        self._request = self._ai.ask(platform, classification_prompt(content, index))
        if self._request is None:
            self._save(content, origin, None, acknowledged)
            return
        self.busyChanged.emit(True)
        self._request.done.connect(
            lambda answer, problem: self._classified(content, origin, "" if problem else answer))

    def _classified(self, content: str, origin: str, answer: str) -> None:
        self._request = None
        self.busyChanged.emit(False)
        self._save(content, origin, parse_suggestion(answer), False)

    def _save(self, content: str, origin: str, suggestion: Suggestion | None, acknowledged: bool) -> None:
        if suggestion is None and origin.startswith("demanda"):     # finished work has a place; the Inbox is for doubts
            suggestion = Suggestion(area="Projetos")
        try:
            keeper, now = self._keeper(), self._clock()
            result = keeper.save(keeper.plan(content, origin, now, suggestion), now, acknowledged)
        except (KeeperError, PermissionError) as error:
            self.refused.emit(str(error), False)
        except (OSError, ValueError):
            log.exception("Falha ao salvar no cérebro")
            self.refused.emit("Não foi possível salvar no cérebro. Nada foi alterado.", False)
        else:
            self.saved.emit(result.path, result.reason, result.save_id)

    def undo(self, save_id: str) -> tuple[bool, str]:
        try:
            return True, f"Desfeito. '{self._keeper().undo(save_id)}' voltou a ser como era."
        except (KeeperError, OSError) as error:
            return False, str(error) if isinstance(error, KeeperError) else "Não foi possível desfazer."

    def close(self) -> None:
        request, self._request = self._request, None
        if request is not None:
            request.cancel()
