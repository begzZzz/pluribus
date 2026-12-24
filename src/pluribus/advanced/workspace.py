"""The "Integrar IAs" workspace (0.8b): which blocks are on the canvas and where.

The user may keep several workspaces, each with a name (WorkspaceLibrary); one
is on screen at a time. Block ids are unique across all of them, so a terminal
keeps its session while another workspace is on screen.

Saved in %APPDATA%\\Pluribus\\workspace.json. What is saved is the layout only:
kind, position, size, title, the folder of each terminal, which command-line IA
the user means to run there (only to show a hint; Pluribus never starts it) and
the text the user typed in a note. The one exception is a result block: the final
work of a conversation is kept so the user does not lose it. Terminal output,
demands and the conversations themselves are never written here.

Pure Python: every change returns a new Workspace (immutable), and the store
writes atomically and keeps a damaged file aside instead of crashing.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path, PureWindowsPath

from pluribus.files import write_atomic

SCHEMA_VERSION = 2          # 1 = a single workspace without a name (0.8b), still read
MAX_WORKSPACES = 20
MAX_NAME_CHARS = 40
FIRST_NAME = "Principal"
MAX_BLOCKS = 40
MAX_TITLE_CHARS = 80
MAX_NOTE_CHARS = 20_000
MAX_RESULT_CHARS = 200_000
MIN_WIDTH, MIN_HEIGHT = 200.0, 120.0
MAX_SIZE = 4000.0
MAX_COORDINATE = 100_000.0
MIN_ZOOM, MAX_ZOOM = 0.25, 2.0


class BlockKind(str, Enum):
    TERMINAL = "terminal"
    NOTE = "nota"
    DEMAND = "demanda"   # the live map of the current demand (at most one)
    CONVERSATION = "conversa"   # two IAs talking, with a stop for the user
    RESULT = "resultado"        # the work a conversation produced
    TEAM = "time"               # the IAs talking, live: the demand and the terminals (at most one)


class CliHint(str, Enum):
    """The command-line IA the user means to run in a terminal. Only a hint: the user types the command."""
    NONE = ""
    CLAUDE = "claude"
    CODEX = "codex"
    ANTIGRAVITY = "agy"
    MUSE = "muse"


DEFAULT_SIZES = {
    BlockKind.TERMINAL: (760.0, 460.0),
    BlockKind.NOTE: (280.0, 200.0),
    BlockKind.DEMAND: (900.0, 420.0),
    BlockKind.CONVERSATION: (720.0, 560.0),
    BlockKind.RESULT: (560.0, 560.0),
    BlockKind.TEAM: (720.0, 640.0),
}
DEFAULT_TITLES = {BlockKind.TERMINAL: "Terminal", BlockKind.NOTE: "Nota", BlockKind.DEMAND: "Demanda",
                  BlockKind.CONVERSATION: "Conversa entre IAs", BlockKind.RESULT: "Resultado",
                  BlockKind.TEAM: "Conversa do time"}


class WorkspaceError(ValueError):
    """A change the workspace does not allow."""


def _finite(value, name: str) -> float:
    if type(value) not in (int, float) or isinstance(value, bool) or not math.isfinite(value):
        raise WorkspaceError(f"{name} precisa ser um número.")
    return float(value)


def _coordinate(value, name: str) -> float:
    number = _finite(value, name)
    if abs(number) > MAX_COORDINATE:
        raise WorkspaceError(f"{name} está fora da área do canvas.")
    return number


def _check_folder(value) -> str | None:
    if value is None:
        return None
    if type(value) is not str or not value.strip():
        raise WorkspaceError("A pasta do terminal precisa ser um caminho.")
    if not PureWindowsPath(value).is_absolute() and not Path(value).is_absolute():
        raise WorkspaceError("A pasta do terminal precisa ser um caminho completo.")
    return value


@dataclass(frozen=True)
class Block:
    block_id: str
    kind: BlockKind
    x: float
    y: float
    width: float
    height: float
    title: str
    folder: str | None = None          # terminals only; None = the user's home folder
    cli: CliHint = CliHint.NONE        # terminals only
    text: str = ""                     # notes only

    def __post_init__(self) -> None:
        if type(self.block_id) is not str or not self.block_id.startswith("b") or not self.block_id[1:].isdigit():
            raise WorkspaceError("Identificador de bloco inválido.")
        if type(self.kind) is not BlockKind:
            raise WorkspaceError("Tipo de bloco inválido.")
        object.__setattr__(self, "x", _coordinate(self.x, "x"))
        object.__setattr__(self, "y", _coordinate(self.y, "y"))
        width, height = _finite(self.width, "Largura"), _finite(self.height, "Altura")
        if not (MIN_WIDTH <= width <= MAX_SIZE and MIN_HEIGHT <= height <= MAX_SIZE):
            raise WorkspaceError("Tamanho do bloco fora dos limites.")
        object.__setattr__(self, "width", width)
        object.__setattr__(self, "height", height)
        if type(self.title) is not str or not self.title.strip() or len(self.title) > MAX_TITLE_CHARS:
            raise WorkspaceError(f"O título precisa ter de 1 a {MAX_TITLE_CHARS} caracteres.")
        object.__setattr__(self, "title", self.title.strip())
        if type(self.cli) is not CliHint:
            raise WorkspaceError("IA de terminal inválida.")
        limit = MAX_RESULT_CHARS if self.kind is BlockKind.RESULT else MAX_NOTE_CHARS
        if type(self.text) is not str or len(self.text) > limit:
            raise WorkspaceError("O texto do bloco é longo demais.")
        if self.kind is not BlockKind.TERMINAL and (self.folder is not None or self.cli is not CliHint.NONE):
            raise WorkspaceError("Só terminais têm pasta e IA.")
        if self.kind not in (BlockKind.NOTE, BlockKind.RESULT) and self.text:
            raise WorkspaceError("Só notas e resultados têm texto.")
        object.__setattr__(self, "folder", _check_folder(self.folder))

    def to_dict(self) -> dict:
        return {"id": self.block_id, "kind": self.kind.value, "x": self.x, "y": self.y, "width": self.width,
                "height": self.height, "title": self.title, "folder": self.folder, "cli": self.cli.value,
                "text": self.text}


@dataclass(frozen=True)
class Viewport:
    zoom: float = 1.0
    x: float = 0.0    # canvas point shown at the top-left corner
    y: float = 0.0

    def __post_init__(self) -> None:
        zoom = _finite(self.zoom, "Zoom")
        if not MIN_ZOOM <= zoom <= MAX_ZOOM:
            raise WorkspaceError("Zoom fora dos limites.")
        object.__setattr__(self, "zoom", zoom)
        object.__setattr__(self, "x", _coordinate(self.x, "x"))
        object.__setattr__(self, "y", _coordinate(self.y, "y"))


@dataclass(frozen=True)
class Workspace:
    blocks: tuple[Block, ...] = ()
    viewport: Viewport = field(default_factory=Viewport)

    def __post_init__(self) -> None:
        if type(self.blocks) is not tuple or any(type(block) is not Block for block in self.blocks):
            raise WorkspaceError("Lista de blocos inválida.")
        if len(self.blocks) > MAX_BLOCKS:
            raise WorkspaceError(f"O canvas aceita até {MAX_BLOCKS} blocos.")
        ids = [block.block_id for block in self.blocks]
        if len(set(ids)) != len(ids):
            raise WorkspaceError("Blocos com o mesmo identificador.")
        if sum(1 for block in self.blocks if block.kind is BlockKind.DEMAND) > 1:
            raise WorkspaceError("Só cabe um bloco de demanda.")
        if sum(1 for block in self.blocks if block.kind is BlockKind.TEAM) > 1:
            raise WorkspaceError("Só cabe uma conversa do time.")
        if type(self.viewport) is not Viewport:
            raise WorkspaceError("Visão inválida.")

    # ----- reading ----------------------------------------------------------------------
    def block(self, block_id: str) -> Block:
        for block in self.blocks:
            if block.block_id == block_id:
                return block
        raise WorkspaceError("Bloco desconhecido.")

    def _next_id(self) -> str:
        used = [int(block.block_id[1:]) for block in self.blocks]
        return f"b{max(used, default=0) + 1}"

    def _with(self, block: Block) -> "Workspace":
        return replace(self, blocks=tuple(block if item.block_id == block.block_id else item for item in self.blocks))

    # ----- changes (each returns a new Workspace) -----------------------------------------
    def add(self, kind: BlockKind, x: float, y: float, title: str | None = None, folder: str | None = None,
            cli: CliHint = CliHint.NONE, block_id: str | None = None) -> tuple["Workspace", Block]:
        if type(kind) is not BlockKind:
            raise WorkspaceError("Tipo de bloco inválido.")
        if len(self.blocks) >= MAX_BLOCKS:
            raise WorkspaceError(f"O canvas aceita até {MAX_BLOCKS} blocos.")
        if kind is BlockKind.DEMAND and any(block.kind is BlockKind.DEMAND for block in self.blocks):
            raise WorkspaceError("Só cabe um bloco de demanda.")
        width, height = DEFAULT_SIZES[kind]
        block = Block(block_id or self._next_id(), kind, x, y, width, height, title or DEFAULT_TITLES[kind], folder, cli)
        return replace(self, blocks=self.blocks + (block,)), block

    def move(self, block_id: str, x: float, y: float) -> "Workspace":
        return self._with(replace(self.block(block_id), x=x, y=y))

    def resize(self, block_id: str, width: float, height: float) -> "Workspace":
        """Sizes beyond the limits are clamped (dragging a corner should never fail)."""
        width = min(max(_finite(width, "Largura"), MIN_WIDTH), MAX_SIZE)
        height = min(max(_finite(height, "Altura"), MIN_HEIGHT), MAX_SIZE)
        return self._with(replace(self.block(block_id), width=width, height=height))

    def rename(self, block_id: str, title: str) -> "Workspace":
        return self._with(replace(self.block(block_id), title=title))

    def set_note_text(self, block_id: str, text: str) -> "Workspace":
        block = self.block(block_id)
        if block.kind is not BlockKind.NOTE:
            raise WorkspaceError("Só notas têm texto.")
        return self._with(replace(block, text=text))

    def set_result(self, block_id: str, text: str, title: str) -> "Workspace":
        block = self.block(block_id)
        if block.kind is not BlockKind.RESULT:
            raise WorkspaceError("Este bloco não é um resultado.")
        return self._with(replace(block, text=text, title=title))

    def set_terminal(self, block_id: str, folder: str | None, cli: CliHint) -> "Workspace":
        block = self.block(block_id)
        if block.kind is not BlockKind.TERMINAL:
            raise WorkspaceError("Só terminais têm pasta e IA.")
        return self._with(replace(block, folder=folder, cli=cli))

    def remove(self, block_id: str) -> "Workspace":
        self.block(block_id)
        return replace(self, blocks=tuple(block for block in self.blocks if block.block_id != block_id))

    def bring_to_front(self, block_id: str) -> "Workspace":
        """The last block is drawn on top."""
        block = self.block(block_id)
        return replace(self, blocks=tuple(item for item in self.blocks if item.block_id != block_id) + (block,))

    def with_viewport(self, zoom: float, x: float, y: float) -> "Workspace":
        return replace(self, viewport=Viewport(min(max(_finite(zoom, "Zoom"), MIN_ZOOM), MAX_ZOOM), x, y))

    def to_dict(self) -> dict:
        return {"blocks": [block.to_dict() for block in self.blocks],
                "viewport": {"zoom": self.viewport.zoom, "x": self.viewport.x, "y": self.viewport.y}}


def _check_name(value) -> str:
    if type(value) is not str or not value.strip():
        raise WorkspaceError("O workspace precisa de um nome.")
    name = " ".join(value.split())
    if len(name) > MAX_NAME_CHARS:
        raise WorkspaceError(f"O nome aceita até {MAX_NAME_CHARS} letras.")
    return name


@dataclass(frozen=True)
class NamedWorkspace:
    workspace_id: str
    name: str
    workspace: Workspace = field(default_factory=Workspace)

    def __post_init__(self) -> None:
        if type(self.workspace_id) is not str or not self.workspace_id[1:].isdecimal() \
                or self.workspace_id[0] != "w":
            raise WorkspaceError("Identificador de workspace inválido.")
        if type(self.workspace) is not Workspace:
            raise WorkspaceError("Workspace inválido.")
        object.__setattr__(self, "name", _check_name(self.name))


@dataclass(frozen=True)
class WorkspaceLibrary:
    """Every workspace of the user and which one is on screen. Never empty."""
    entries: tuple[NamedWorkspace, ...] = (NamedWorkspace("w1", FIRST_NAME),)
    active_id: str = "w1"

    def __post_init__(self) -> None:
        if type(self.entries) is not tuple or not self.entries \
                or any(type(entry) is not NamedWorkspace for entry in self.entries):
            raise WorkspaceError("Lista de workspaces inválida.")
        if len(self.entries) > MAX_WORKSPACES:
            raise WorkspaceError(f"Cabem até {MAX_WORKSPACES} workspaces.")
        ids = [entry.workspace_id for entry in self.entries]
        names = [entry.name.casefold() for entry in self.entries]
        blocks = [block.block_id for entry in self.entries for block in entry.workspace.blocks]
        if len(set(ids)) != len(ids) or len(set(blocks)) != len(blocks):
            raise WorkspaceError("Identificador repetido.")
        if len(set(names)) != len(names):
            raise WorkspaceError("Já existe um workspace com esse nome.")
        if self.active_id not in ids:
            raise WorkspaceError("Workspace desconhecido.")

    def entry(self, workspace_id: str) -> NamedWorkspace:
        for entry in self.entries:
            if entry.workspace_id == workspace_id:
                return entry
        raise WorkspaceError("Workspace desconhecido.")

    @property
    def active(self) -> Workspace:
        return self.entry(self.active_id).workspace

    def owner_of(self, block_id: str) -> str | None:
        """The workspace that holds a block (it may not be the one on screen)."""
        return next((entry.workspace_id for entry in self.entries
                     if any(block.block_id == block_id for block in entry.workspace.blocks)), None)

    def next_block_id(self) -> str:
        used = [int(block.block_id[1:]) for entry in self.entries for block in entry.workspace.blocks]
        return f"b{max(used, default=0) + 1}"

    def with_workspace(self, workspace_id: str, workspace: Workspace) -> "WorkspaceLibrary":
        self.entry(workspace_id)
        return replace(self, entries=tuple(replace(entry, workspace=workspace) if entry.workspace_id == workspace_id
                                           else entry for entry in self.entries))

    def free_name(self) -> str:
        names = {entry.name.casefold() for entry in self.entries}
        number = len(self.entries) + 1
        while f"workspace {number}" in names:
            number += 1
        return f"Workspace {number}"

    def create(self, name: str | None = None) -> "WorkspaceLibrary":
        """A new empty workspace, already on screen."""
        number = max(int(entry.workspace_id[1:]) for entry in self.entries) + 1
        entry = NamedWorkspace(f"w{number}", self.free_name() if name is None else name)
        return WorkspaceLibrary(self.entries + (entry,), entry.workspace_id)

    def switch(self, workspace_id: str) -> "WorkspaceLibrary":
        return replace(self, active_id=workspace_id)

    def rename(self, workspace_id: str, name: str) -> "WorkspaceLibrary":
        self.entry(workspace_id)
        return replace(self, entries=tuple(replace(entry, name=name) if entry.workspace_id == workspace_id
                                           else entry for entry in self.entries))

    def delete(self, workspace_id: str) -> "WorkspaceLibrary":
        self.entry(workspace_id)
        if len(self.entries) == 1:
            raise WorkspaceError("Este é o único workspace; crie outro antes de excluir.")
        index = [entry.workspace_id for entry in self.entries].index(workspace_id)
        kept = tuple(entry for entry in self.entries if entry.workspace_id != workspace_id)
        active = self.active_id if self.active_id != workspace_id else kept[max(index - 1, 0)].workspace_id
        return WorkspaceLibrary(kept, active)

    def to_dict(self) -> dict:
        return {"schema_version": SCHEMA_VERSION, "active": self.active_id,
                "workspaces": [{"id": entry.workspace_id, "name": entry.name, **entry.workspace.to_dict()}
                               for entry in self.entries]}


# ----- loading and saving -------------------------------------------------------------------

def default_workspace_path() -> Path:
    """%APPDATA%\\Pluribus\\workspace.json on Windows; ~/.pluribus elsewhere."""
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) / "Pluribus" if appdata else Path.home() / ".pluribus"
    return base / "workspace.json"


@dataclass(frozen=True)
class WorkspaceLoad:
    workspace: Workspace
    problems: tuple[str, ...] = ()


def _block_from(raw) -> Block:
    if type(raw) is not dict:
        raise WorkspaceError("Bloco inválido.")
    try:
        kind = BlockKind(raw.get("kind"))
        cli = CliHint(raw.get("cli", ""))
    except ValueError:
        raise WorkspaceError("Tipo de bloco inválido.") from None
    return Block(raw.get("id"), kind, raw.get("x"), raw.get("y"), raw.get("width"), raw.get("height"),
                 raw.get("title"), raw.get("folder"), cli, raw.get("text", ""))


def workspace_from_dict(raw) -> WorkspaceLoad:
    """Keep every valid block; a damaged block is dropped and reported, never fatal."""
    if type(raw) is not dict:
        return WorkspaceLoad(Workspace(), ("invalid_json",))
    problems: list[str] = []
    version = raw.get("schema_version", SCHEMA_VERSION)
    if type(version) is not int or version > SCHEMA_VERSION:
        problems.append("unsupported_version")
    blocks: list[Block] = []
    raw_blocks = raw.get("blocks", [])
    if type(raw_blocks) is not list:
        raw_blocks, problems = [], problems + ["invalid_blocks"]
    has_demand = False
    for item in raw_blocks:
        try:
            block = _block_from(item)
        except (WorkspaceError, TypeError):
            problems.append("invalid_block")
            continue
        if any(existing.block_id == block.block_id for existing in blocks) or len(blocks) >= MAX_BLOCKS \
                or (block.kind is BlockKind.DEMAND and has_demand):
            problems.append("invalid_block")
            continue
        has_demand = has_demand or block.kind is BlockKind.DEMAND
        blocks.append(block)
    viewport = Viewport()
    raw_view = raw.get("viewport")
    if raw_view is not None:
        try:
            if type(raw_view) is not dict:
                raise WorkspaceError("Visão inválida.")
            viewport = Viewport(raw_view.get("zoom", 1.0), raw_view.get("x", 0.0), raw_view.get("y", 0.0))
        except WorkspaceError:
            problems.append("invalid_viewport")
    return WorkspaceLoad(Workspace(tuple(blocks), viewport), tuple(problems))


@dataclass(frozen=True)
class LibraryLoad:
    library: WorkspaceLibrary
    problems: tuple[str, ...] = ()

    @property
    def workspace(self) -> Workspace:
        return self.library.active


def library_from_dict(raw) -> LibraryLoad:
    """Read the file of any known version, keeping everything that is valid."""
    if type(raw) is not dict or "workspaces" not in raw:   # version 1, or not a workspace file at all
        loaded = workspace_from_dict(raw)
        return LibraryLoad(WorkspaceLibrary((NamedWorkspace("w1", FIRST_NAME, loaded.workspace),)), loaded.problems)
    problems: list[str] = []
    version = raw.get("schema_version")
    if type(version) is not int or version > SCHEMA_VERSION:
        problems.append("unsupported_version")
    items = raw["workspaces"]
    if type(items) is not list:
        items, problems = [], problems + ["invalid_workspace"]
    library: WorkspaceLibrary | None = None
    for item in items:
        try:
            if type(item) is not dict:
                raise WorkspaceError("Workspace inválido.")
            loaded = workspace_from_dict({key: item[key] for key in ("blocks", "viewport") if key in item})
            taken = {block.block_id for entry in (library.entries if library else ()) for block in entry.workspace.blocks}
            blocks = tuple(block for block in loaded.workspace.blocks if block.block_id not in taken)
            if len(blocks) != len(loaded.workspace.blocks):
                problems.append("invalid_block")
            entry = NamedWorkspace(item.get("id"), item.get("name"), replace(loaded.workspace, blocks=blocks))
            library = WorkspaceLibrary((library.entries if library else ()) + (entry,),
                                       library.active_id if library else entry.workspace_id)
            problems += loaded.problems
        except (WorkspaceError, TypeError):
            problems.append("invalid_workspace")
    if library is None:
        return LibraryLoad(WorkspaceLibrary(), tuple(problems) or ("invalid_workspace",))
    if any(entry.workspace_id == raw.get("active") for entry in library.entries):
        library = library.switch(raw["active"])
    return LibraryLoad(library, tuple(problems))


class WorkspaceStore:
    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else default_workspace_path()

    def load(self) -> LibraryLoad:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return LibraryLoad(WorkspaceLibrary())
        except OSError:
            return LibraryLoad(WorkspaceLibrary(), ("unreadable",))
        except UnicodeDecodeError:
            return LibraryLoad(WorkspaceLibrary(), ("invalid_json",))
        try:
            raw = json.loads(text)
        except (ValueError, RecursionError):
            return LibraryLoad(WorkspaceLibrary(), ("invalid_json",))
        return library_from_dict(raw)

    def save(self, library: WorkspaceLibrary) -> None:
        if type(library) is not WorkspaceLibrary:
            raise TypeError("library must be WorkspaceLibrary")
        if self.path.exists():
            try:
                json.loads(self.path.read_text(encoding="utf-8"))
            except ValueError:
                # Keep the damaged file for inspection instead of silently discarding it.
                os.replace(self.path, self.path.with_name(self.path.name + ".invalid"))
            except OSError:
                pass
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(self.path, json.dumps(library.to_dict(), ensure_ascii=False, indent=2).encode("utf-8"), ".workspace-")


class InMemoryWorkspaceStore:
    """Non-persistent store, used when no file should be touched (tests, previews)."""

    def __init__(self, workspace: Workspace | None = None) -> None:
        self._library = WorkspaceLibrary((NamedWorkspace("w1", FIRST_NAME, workspace or Workspace()),))

    def load(self) -> LibraryLoad:
        return LibraryLoad(self._library)

    def save(self, library: WorkspaceLibrary) -> None:
        if type(library) is not WorkspaceLibrary:
            raise TypeError("library must be WorkspaceLibrary")
        self._library = library
