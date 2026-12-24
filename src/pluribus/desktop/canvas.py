"""Bridge between the "Integrar IAs" canvas (QML) and the workspace model (0.8c).

QML gets plain lists and maps; every change goes through the Workspace model,
which validates it. Moves and resizes are saved at once (the screen calls them
when a drag ends); zoom and scroll are saved after a short pause so a wheel
spin is one write, not fifty. A failed save never breaks the screen: it shows
a notice and keeps working in memory.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import Property, QObject, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlEngine

from pluribus.advanced.conversation import State
from pluribus.advanced.workspace import BlockKind, Workspace, WorkspaceError, WorkspaceLibrary
from pluribus.desktop.conversations import ConversationManager
from pluribus.memory.keeper import guess_title
from pluribus.desktop.screen_text import for_screen
from pluribus.desktop.terminals import TERMINAL_PAGE, TerminalManager

CANVAS_QML = Path(__file__).resolve().parent / "qml" / "CanvasMain.qml"
VIEWPORT_SAVE_DELAY_MS = 600
_PLAIN_TITLES = ("Nota", "Conversa entre IAs", "Resultado", "Resultado final", "Resultado para avaliar")   # say nothing

_PROBLEM_TEXT = {
    "invalid_json": "O arquivo do canvas estava danificado; começamos um canvas vazio. O arquivo antigo foi guardado.",
    "unreadable": "Não foi possível ler o arquivo do canvas; começamos um canvas vazio.",
    "invalid_block": "Alguns blocos estavam danificados e foram deixados de fora.",
    "invalid_blocks": "Os blocos salvos estavam danificados e foram deixados de fora.",
    "invalid_viewport": "A posição salva do canvas estava danificada; voltamos ao início.",
    "invalid_workspace": "Um workspace salvo estava danificado e foi deixado de fora.",
    "unsupported_version": "O canvas foi salvo por uma versão mais nova do Pluribus; algumas partes podem faltar.",
}


class CanvasBridge(QObject):
    blocksChanged = Signal()
    viewportChanged = Signal()
    demandChanged = Signal()
    noticeChanged = Signal()
    openDemandsRequested = Signal()
    workspacesChanged = Signal()
    workspaceSwitched = Signal()     # another workspace is on screen: blocks and zoom changed together
    terminalHintChanged = Signal()
    keptChanged = Signal()
    teamChanged = Signal()
    teamLiveChanged = Signal()
    toolsChanged = Signal()
    fitRequested = Signal()          # a block was added by Pluribus: bring everything into view

    def __init__(self, store, demand_source: Callable[[], dict | None], parent=None,
                 terminals: TerminalManager | None = None, terminals_available: bool = False,
                 conversations: ConversationManager | None = None,
                 keep: Callable[[str, str, bool], None] | None = None, demand_talk=None, terminal_talk=None) -> None:
        super().__init__(parent)
        # The two conversations of the team block: anything with messages() and live().
        self._talks = {"demanda": demand_talk, "terminais": terminal_talk}
        self._talk = "demanda"
        self._tools = None               # what the app does for the terminals (set_tools)
        self._keep = keep                    # "Salvar no cérebro": (content, origin, choose the place on this PC)
        self._kept: dict[str, str] = {}      # content saved since the app opened -> its save id
        # Terminals need the web engine, which is set up before the app starts (see app.main).
        self._terminals = terminals if terminals is not None else TerminalManager(parent=self)
        if self._terminals.parent() is None:
            self._terminals.setParent(self)
        self._terminals_available = terminals_available
        self._conversations = conversations if conversations is not None else ConversationManager(parent=self)
        self._conversations.resultChanged.connect(self._show_result)
        self._conversations.newTask.connect(lambda block_id: self._results.pop(block_id, None))
        self._results: dict[str, str] = {}   # conversation block -> its result block
        self._store = store
        self._demand_source = demand_source
        loaded = store.load()
        self._library: WorkspaceLibrary = loaded.library
        problems = dict.fromkeys(_PROBLEM_TEXT[p] for p in loaded.problems if p in _PROBLEM_TEXT)
        self._notice = " ".join(problems)
        self._demand = demand_source() or {}
        self._viewport_timer = QTimer(self)
        self._viewport_timer.setSingleShot(True)
        self._viewport_timer.setInterval(VIEWPORT_SAVE_DELAY_MS)
        self._viewport_timer.timeout.connect(self._save)
        self._terminals.runningChanged.connect(self._refresh_workspaces)
        self._terminals.clisChanged.connect(self.terminalHintChanged)
        self._shown_workspaces = self._get_workspaces()

    # ----- properties read by QML ----------------------------------------------------------
    def _get_blocks(self) -> list:
        return [self._drawn(block) for block in self.workspace.blocks]

    @staticmethod
    def _drawn(block) -> dict:
        shown = block.to_dict()
        return shown | {"text": for_screen(block.text)} if block.kind is BlockKind.RESULT else shown

    def _get_canvas_blocks(self) -> list:
        """What the screen keeps: the blocks of the workspace on screen, plus the terminals already
        opened in the others (hidden, so switching never interrupts or redraws an IA at work)."""
        shown = [dict(self._drawn(block), shown=True) for block in self.workspace.blocks]
        hidden = [dict(block.to_dict(), shown=False) for entry in self._library.entries
                  if entry.workspace_id != self._library.active_id for block in entry.workspace.blocks
                  if self._terminals.was_started(block.block_id)]
        return shown + hidden

    def _get_workspaces(self) -> list:
        result = []
        for entry in self._library.entries:
            running = sum(1 for block in entry.workspace.blocks if self._terminals.is_running(block.block_id))
            result.append({"id": entry.workspace_id, "name": entry.name, "running": running,
                           "active": entry.workspace_id == self._library.active_id})
        return result

    def _refresh_workspaces(self) -> None:
        """Announce the tabs only when they change: a terminal goes from working to waiting many
        times a minute, and rebuilding the tabs would interrupt a name being typed."""
        now = self._get_workspaces()
        if now != self._shown_workspaces:
            self._shown_workspaces = now
            self.workspacesChanged.emit()

    def _get_viewport(self) -> dict:
        view = self.workspace.viewport
        return {"zoom": view.zoom, "x": view.x, "y": view.y}

    def _get_demand(self) -> dict:
        return self._demand

    def _get_notice(self) -> str:
        return self._notice

    def _get_has_demand_block(self) -> bool:
        return any(block.kind is BlockKind.DEMAND for block in self.workspace.blocks)

    blocks = Property("QVariantList", _get_blocks, notify=blocksChanged)
    canvasBlocks = Property("QVariantList", _get_canvas_blocks, notify=blocksChanged)
    workspaces = Property("QVariantList", _get_workspaces, notify=workspacesChanged)
    viewport = Property("QVariantMap", _get_viewport, notify=viewportChanged)
    demand = Property("QVariantMap", _get_demand, notify=demandChanged)
    notice = Property(str, _get_notice, notify=noticeChanged)
    hasDemandBlock = Property(bool, _get_has_demand_block, notify=blocksChanged)

    def _get_terminals_available(self) -> bool:
        return self._terminals_available

    def _get_terminal_page_url(self) -> QUrl:
        return QUrl.fromLocalFile(str(TERMINAL_PAGE))

    def _get_terminal_hint(self) -> str:
        clis = self._terminals.clis
        if not clis:
            return ("Nenhuma IA de linha de comando foi encontrada neste PC. "
                    "Se você instalar uma, digite o nome dela no terminal.")
        names = ", ".join(cli["name"] for cli in clis)
        notes = " ".join(cli["note"] for cli in clis if cli["note"])
        return (f"Encontradas neste PC: {names}. Digite o nome no terminal para abrir. Para elas conversarem à vista, peça: "
                "\"pergunte ao Codex e ao Agy\". " + notes)

    terminalsAvailable = Property(bool, _get_terminals_available, constant=True)
    terminalPageUrl = Property(QUrl, _get_terminal_page_url, constant=True)
    terminalHint = Property(str, _get_terminal_hint, notify=terminalHintChanged)

    @property
    def terminals(self) -> TerminalManager:
        return self._terminals

    @property
    def conversations(self) -> ConversationManager:
        return self._conversations

    @property
    def workspace(self) -> Workspace:
        """The workspace on screen."""
        return self._library.active

    @property
    def library(self) -> WorkspaceLibrary:
        return self._library

    # ----- internals -----------------------------------------------------------------------
    def _set_notice(self, text: str) -> None:
        if text != self._notice:
            self._notice = text
            self.noticeChanged.emit()

    def _save(self) -> None:
        try:
            self._store.save(self._library)
        except OSError:
            self._set_notice("Não foi possível salvar o canvas. As mudanças valem até você fechar o Pluribus.")

    def _apply(self, change: Callable[[Workspace], Workspace], announce: bool = True,
               block_id: str | None = None) -> bool:
        """Change the workspace on screen, or the one that holds `block_id` (a note may be saved
        just after the user switched to another workspace)."""
        target = (self._library.owner_of(block_id) if block_id else None) or self._library.active_id
        try:
            self._library = self._library.with_workspace(target, change(self._library.entry(target).workspace))
        except (WorkspaceError, TypeError) as error:
            self._set_notice(str(error))
            if announce:
                self.blocksChanged.emit()  # put a block dragged to an invalid place back where it was
            return False
        self._save()
        if announce:
            self.blocksChanged.emit()
        return True

    # ----- slots called by QML -------------------------------------------------------------
    @Slot(float, float, result=str)
    def addNote(self, x: float, y: float) -> str:
        return self._add(BlockKind.NOTE, x, y)

    @Slot(float, float, result=str)
    def addDemand(self, x: float, y: float) -> str:
        return self._add(BlockKind.DEMAND, x, y)

    def _add(self, kind: BlockKind, x: float, y: float) -> str:
        created: list = []

        def change(workspace: Workspace) -> Workspace:
            workspace, block = workspace.add(kind, x, y, block_id=self._library.next_block_id())
            created.append(block.block_id)
            return workspace

        return created[0] if self._apply(change) else ""

    @Slot(float, float, result=str)
    def addTerminal(self, x: float, y: float) -> str:
        if not self._terminals_available:
            return ""
        block_id = self._add(BlockKind.TERMINAL, x, y)
        if block_id:
            self._terminals.refresh_clis()
            self.terminal(block_id).start()  # the user just asked for it; restored ones wait for a click
        return block_id

    @Slot(float, float, result=str)
    def addConversation(self, x: float, y: float) -> str:
        return self._add(BlockKind.CONVERSATION, x, y)

    @Slot(str, result=QObject)
    def conversation(self, block_id: str):
        block = self._find_block(block_id)
        if block is None or block.kind is not BlockKind.CONVERSATION:
            return None
        session = self._conversations.session(block_id)
        QQmlEngine.setObjectOwnership(session, QQmlEngine.ObjectOwnership.CppOwnership)
        return session

    def _show_result(self, conversation_id: str, text: str, final: bool) -> None:
        """Put the work in the result block of this conversation, beside it, creating it if needed."""
        source = self._find_block(conversation_id)
        if source is None:
            return
        known = self._find_block(self._results.get(conversation_id, ""))
        block_id = known.block_id if known else self._library.next_block_id()

        def change(workspace: Workspace) -> Workspace:
            if known is None:
                workspace, _ = workspace.add(BlockKind.RESULT, source.x + source.width + 30, source.y, block_id=block_id)
            return workspace.set_result(block_id, text, "Resultado final" if final else "Resultado para avaliar")

        if self._apply(change, block_id=conversation_id):
            self._results[conversation_id] = block_id

    @Slot(str)
    def copyResult(self, block_id: str) -> None:
        block = self._find_block(block_id)
        if block is not None and block.kind is BlockKind.RESULT:
            QGuiApplication.clipboard().setText(block.text)

    # ----- the IAs talking, live (1.0) -------------------------------------------------------
    def _get_team(self) -> dict:
        shown = {key: talk.messages() if talk is not None else [] for key, talk in self._talks.items()}
        return {"tab": self._talk, "messages": shown[self._talk], "demanda": len(shown["demanda"]),
                "terminais": len(shown["terminais"]), "ask": self._tools.pending() if self._tools is not None else {}}

    def _get_team_live(self) -> list:
        talk = self._talks[self._talk]
        return talk.live() if talk is not None else []

    team = Property("QVariantMap", _get_team, notify=teamChanged)
    teamLive = Property("QVariantList", _get_team_live, notify=teamLiveChanged)
    hasTeamBlock = Property(bool, lambda self: any(b.kind is BlockKind.TEAM for b in self.workspace.blocks),
                            notify=blocksChanged)

    @Slot(str)
    def showTalk(self, tab: str) -> None:
        if tab in self._talks:
            self._talk = tab
            self.teamChanged.emit()
            self.teamLiveChanged.emit()

    @Slot(float, float, result=str)
    def addTeam(self, x: float, y: float) -> str:
        return self._add(BlockKind.TEAM, x, y)

    def set_tools(self, tools) -> None:
        self._tools = tools
        self.toolsChanged.emit()

    hasTools = Property(bool, lambda self: self._tools is not None, notify=toolsChanged)

    @Slot()
    def runSite(self) -> None:
        if self._tools is not None:
            self._tools.run()

    @Slot()
    def giveImage(self) -> None:
        if self._tools is not None:
            self._tools.image()

    @Slot(bool)
    def answerDemand(self, yes: bool) -> None:
        if self._tools is not None:
            (self._tools.accept if yes else self._tools.refuse)()

    def ensure_terminal(self) -> None:
        """A terminal on the canvas, for the user to go on with the work."""
        blocks = self.workspace.blocks
        if any(block.kind is BlockKind.TERMINAL for block in blocks):
            return
        if self.addTerminal(max((b.x + b.width + 30 for b in blocks), default=40.0), min((b.y for b in blocks), default=40.0)):
            self.fitRequested.emit()

    def follow(self, tab: str) -> None:
        """A conversation has just begun: show it on the canvas, beside what is already there."""
        self.showTalk(tab)
        if self.hasTeamBlock:
            return
        blocks = self.workspace.blocks
        if self._add(BlockKind.TEAM, max((b.x + b.width + 30 for b in blocks), default=40.0),
                     min((b.y for b in blocks), default=40.0)):
            self.fitRequested.emit()

    # ----- "Salvar no cérebro" (1.0) ---------------------------------------------------------
    def _to_keep(self, block_id: str, typed: str) -> tuple[str, str, bool]:
        """(content, origin, local). `typed` is the text of a note as it is on the screen now."""
        block = self._find_block(block_id)
        if block is None:
            return "", "", False
        title = "" if block.title in _PLAIN_TITLES else block.title
        if block.kind is BlockKind.CONVERSATION:
            talk = self._conversations.session(block_id).conversation
            if talk is None or not talk.messages or talk.state is State.RUNNING:
                return "", "", False
            parts = [f"# {title or guess_title(talk.task)}", f"## Tarefa\n\n{talk.task}"]
            parts += [f"## {message.speaker}\n\n{message.text}" for message in talk.messages]
            return "\n\n".join(parts), f"conversa entre {' e '.join(talk.speakers)}", False
        text = typed if block.kind is BlockKind.NOTE else block.text if block.kind is BlockKind.RESULT else ""
        if not text.strip():
            return "", "", False
        origin = "nota do Integrar IAs" if block.kind is BlockKind.NOTE else "resultado de uma conversa entre IAs"
        # A note was never sent to an IA: the place is chosen on this PC, without showing it to one.
        return f"# {title}\n\n{text}" if title else text, origin, block.kind is BlockKind.NOTE

    @Slot(str, str, result=str)
    def keepState(self, block_id: str, typed: str) -> str:
        """"" (nothing to save), "ready" or "kept" (exactly this text is already there)."""
        content = self._to_keep(block_id, typed)[0] if self._keep is not None else ""
        return "" if not content else "kept" if content in self._kept else "ready"

    @Slot(str, str)
    def keepBlock(self, block_id: str, typed: str) -> None:
        if self.keepState(block_id, typed) == "ready":
            self._keep(*self._to_keep(block_id, typed))

    def on_kept(self, content: str, save_id: str) -> None:
        self._kept[content] = save_id
        self.keptChanged.emit()

    def on_undone(self, save_id: str) -> None:
        self._kept = {content: known for content, known in self._kept.items() if known != save_id}
        self.keptChanged.emit()

    def _find_block(self, block_id: str):
        return next((block for entry in self._library.entries for block in entry.workspace.blocks
                     if block.block_id == block_id), None)

    @Slot(str, result=QObject)
    def terminal(self, block_id: str):
        """The session of a terminal block (created on first use, not started)."""
        block = self._find_block(block_id)
        if block is None or block.kind is not BlockKind.TERMINAL:
            return None
        session = self._terminals.session(block_id, block.folder)
        QQmlEngine.setObjectOwnership(session, QQmlEngine.ObjectOwnership.CppOwnership)
        return session

    @Slot(str, result=str)
    def terminalFolder(self, block_id: str) -> str:
        block = self._find_block(block_id)
        if block is None or block.kind is not BlockKind.TERMINAL:
            return ""
        return block.folder or self._terminals.home

    @Slot(str, float, float)
    def moveBlock(self, block_id: str, x: float, y: float) -> None:
        self._apply(lambda workspace: workspace.move(block_id, x, y))

    @Slot(str, float, float)
    def resizeBlock(self, block_id: str, width: float, height: float) -> None:
        self._apply(lambda workspace: workspace.resize(block_id, width, height))

    @Slot(str, str)
    def renameBlock(self, block_id: str, title: str) -> None:
        self._apply(lambda workspace: workspace.rename(block_id, title))

    @Slot(str, str)
    def setNoteText(self, block_id: str, text: str) -> None:
        # The text field already shows the text; no need to rebuild every block.
        self._apply(lambda workspace: workspace.set_note_text(block_id, text), announce=False,
                    block_id=block_id)

    @Slot(str)
    def removeBlock(self, block_id: str) -> None:
        if self._apply(lambda workspace: workspace.remove(block_id)):
            self._conversations.remove(block_id)
            self._terminals.remove(block_id)  # removing a terminal block ends its PowerShell

    @Slot(str)
    def bringToFront(self, block_id: str) -> None:
        if self.workspace.blocks and self.workspace.blocks[-1].block_id == block_id:
            return
        self._apply(lambda workspace: workspace.bring_to_front(block_id))

    @Slot(float, float, float)
    def setViewport(self, zoom: float, x: float, y: float) -> None:
        try:
            self._library = self._library.with_workspace(self._library.active_id,
                                                         self.workspace.with_viewport(zoom, x, y))
        except WorkspaceError:
            return
        self.viewportChanged.emit()
        self._viewport_timer.start()

    # ----- workspaces ----------------------------------------------------------------------
    def _change_library(self, change: Callable[[WorkspaceLibrary], WorkspaceLibrary]) -> bool:
        before = self._library.active_id
        try:
            self._library = change(self._library)
        except WorkspaceError as error:
            self._set_notice(str(error))
            return False
        self._viewport_timer.stop()   # a pending zoom is in the library already
        self._save()
        self._refresh_workspaces()
        if self._library.active_id != before:
            self.blocksChanged.emit()
            self.viewportChanged.emit()
            self.workspaceSwitched.emit()
        return True

    @Slot(result=str)
    def newWorkspace(self) -> str:
        """Create an empty workspace with a provisional name and show it; returns its id or ""."""
        return self._library.active_id if self._change_library(lambda library: library.create()) else ""

    @Slot(str)
    def switchWorkspace(self, workspace_id: str) -> None:
        if workspace_id != self._library.active_id:
            self._change_library(lambda library: library.switch(workspace_id))

    @Slot(str, str, result=bool)
    def renameWorkspace(self, workspace_id: str, name: str) -> bool:
        return self._change_library(lambda library: library.rename(workspace_id, name))

    @Slot(str)
    def deleteWorkspace(self, workspace_id: str) -> None:
        """The screen asked for confirmation; the terminals of this workspace end with it."""
        gone = [block.block_id for entry in self._library.entries if entry.workspace_id == workspace_id
                for block in entry.workspace.blocks]
        if self._change_library(lambda library: library.delete(workspace_id)):
            for block_id in gone:
                self._conversations.remove(block_id)
                self._terminals.remove(block_id)
            self.blocksChanged.emit()

    @Slot()
    def dismissNotice(self) -> None:
        self._set_notice("")

    @Slot()
    def openDemands(self) -> None:
        self.openDemandsRequested.emit()

    @Slot()
    def refreshDemand(self) -> None:
        self._demand = self._demand_source() or {}
        self.demandChanged.emit()

    def flush(self) -> None:
        """Save a pending zoom/scroll now (the window is closing)."""
        if self._viewport_timer.isActive():
            self._viewport_timer.stop()
            self._save()


def canvas_qml_url() -> QUrl:
    return QUrl.fromLocalFile(str(CANVAS_QML))


def create_canvas_widget(bridge: CanvasBridge, parent=None, image_providers=None):
    from pluribus.desktop.home import create_qml_widget
    widget, errors = create_qml_widget("canvas", bridge, canvas_qml_url(), parent, image_providers)
    if widget is not None:
        widget._bridge = bridge  # keep the bridge alive as long as the screen
    return widget, errors
