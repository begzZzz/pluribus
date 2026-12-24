"""Read-only discovery, browsing and search for the user's Markdown memory.

The memory folder is chosen by each user; nothing here points at a specific
person's folder. Two layouts exist:

- ``CEREBRO_LAYOUT``: the structured template (numbered theme folders, entry
  file, primary context and origin sources), recognized when present.
- ``GENERIC_LAYOUT``: any folder of Markdown files; top-level folders become
  areas and a folder named "Inbox" (optionally numbered) holds pending items.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path


THEME_FOLDERS = tuple(f"{index:02d}-{name}" for index, name in enumerate(
    ("Perfil", "Trabalho", "Projetos", "Pessoal", "Decisoes", "Inbox", "Exportacoes-IA", "Regras"),
    start=1,
))
ENTRY_FILE = "00-Inicio.md"
PRIMARY_CONTEXT = "01-Perfil/contexto-definitivo.md"
ORIGIN_SOURCES = ("01-Perfil/contexto-mestre-muse.md", "01-Perfil/perfil-mestre.md")
HIERARCHY = (
    "Conversa atual",
    PRIMARY_CONTEXT,
    "Arquivos temáticos das demais pastas",
    *ORIGIN_SOURCES,
    "Memórias internas das IAs",
)
LAYOUT_CHOICES = ("auto", "cerebro", "generic")
_PREFIX = re.compile(r"^\d+[\s._-]*")


@dataclass(frozen=True)
class MemoryLayout:
    name: str
    required_folders: tuple[str, ...] = ()
    entry_file: str | None = None
    primary_context: str | None = None
    origin_sources: tuple[str, ...] = ()
    inbox_folder: str | None = None


CEREBRO_LAYOUT = MemoryLayout("cerebro", THEME_FOLDERS, ENTRY_FILE, PRIMARY_CONTEXT, ORIGIN_SOURCES, "06-Inbox")
GENERIC_LAYOUT = MemoryLayout("generic")


def area_label(folder: str) -> str:
    """'02-Trabalho' -> 'Trabalho'; 'Exportacoes-IA' -> 'Exportacoes IA'."""
    label = _PREFIX.sub("", folder).replace("-", " ").replace("_", " ").strip()
    return label or folder


@dataclass(frozen=True)
class MemoryDocument:
    relative_path: str
    category: str
    is_primary_context: bool = False
    is_origin_source: bool = False
    is_inbox: bool = False


@dataclass(frozen=True)
class MemoryArea:
    folder: str
    label: str
    document_count: int


@dataclass(frozen=True)
class MemoryStatus:
    root_exists: bool
    recognized: bool
    existing_folders: tuple[str, ...]
    missing_folders: tuple[str, ...]
    entry_exists: bool
    primary_context_exists: bool
    inbox_count: int
    document_count: int
    configured: bool = True
    layout: str = CEREBRO_LAYOUT.name


class MemoryService:
    """Discovers and reads Markdown files without providing any write operation."""

    def __init__(self, root: Path | str | None = None, layout: str = "auto") -> None:
        if layout not in LAYOUT_CHOICES:
            raise ValueError(f"layout must be one of {LAYOUT_CHOICES}")
        configured = root or os.environ.get("PLURIBUS_MEMORY_PATH")
        self.root: Path | None = Path(configured).expanduser() if configured else None
        self._layout_choice = layout

    @property
    def configured(self) -> bool:
        return self.root is not None

    @property
    def layout(self) -> MemoryLayout:
        if self._layout_choice == "cerebro":
            return CEREBRO_LAYOUT
        if self._layout_choice == "generic" or self.root is None or not self.root.is_dir():
            return GENERIC_LAYOUT
        # auto: the structured template is recognized by its entry file or theme folders.
        if (self.root / ENTRY_FILE).is_file() or any((self.root / name).is_dir() for name in THEME_FOLDERS):
            return CEREBRO_LAYOUT
        return GENERIC_LAYOUT

    def inbox_folder(self) -> str | None:
        """Name of the Inbox folder when it exists on disk; None otherwise (never created here)."""
        folder = self._inbox_folder(self.layout)
        if folder is None or self.root is None:
            return None
        path = self.root / folder
        return folder if path.is_dir() and not path.is_symlink() else None

    def _inbox_folder(self, layout: MemoryLayout) -> str | None:
        if layout.inbox_folder is not None:
            return layout.inbox_folder
        for folder in self._top_level_folders():
            if area_label(folder).casefold() == "inbox":
                return folder
        return None

    def _top_level_folders(self) -> tuple[str, ...]:
        if self.root is None or not self.root.is_dir():
            return ()
        try:
            entries = sorted(self.root.iterdir(), key=lambda item: item.name.casefold())
        except OSError:
            return ()
        return tuple(entry.name for entry in entries
                     if not entry.name.startswith(".") and entry.is_dir() and not entry.is_symlink())

    def _safe_path(self, relative_path: str) -> Path:
        if self.root is None:
            raise FileNotFoundError(relative_path)
        lexical_root = Path(os.path.abspath(self.root))
        lexical_candidate = Path(os.path.abspath(self.root / relative_path))
        if not lexical_candidate.is_relative_to(lexical_root):
            raise ValueError("O caminho solicitado fica fora da memória central.")
        root = self.root.resolve(strict=True)
        candidate = lexical_candidate.resolve(strict=True)
        if not candidate.is_relative_to(root):
            raise ValueError("O caminho solicitado fica fora da memória central.")
        if not candidate.is_file() or candidate.suffix.lower() != ".md":
            raise FileNotFoundError(relative_path)
        return candidate

    def documents(self) -> tuple[MemoryDocument, ...]:
        if self.root is None or not self.root.is_dir():
            return ()
        layout = self.layout
        inbox = self._inbox_folder(layout)
        root = self.root.resolve()
        documents: list[MemoryDocument] = []
        inside: dict[Path, bool] = {}       # each folder is resolved once: only a link needs more
        for path in sorted(self.root.rglob("*.md"), key=lambda item: item.as_posix().casefold()):
            try:
                if path.parent not in inside:
                    inside[path.parent] = path.parent.resolve(strict=True).is_relative_to(root)
                if (not inside[path.parent] or not path.is_file()
                        or (path.is_symlink() and not path.resolve(strict=True).is_relative_to(root))):
                    continue
                relative = path.relative_to(self.root).as_posix()
            except (OSError, ValueError):
                continue
            parent = Path(relative).parts[0] if len(Path(relative).parts) > 1 else "Raiz"
            documents.append(MemoryDocument(
                relative_path=relative,
                category=parent,
                is_primary_context=layout.primary_context is not None and relative == layout.primary_context,
                is_origin_source=relative in layout.origin_sources,
                is_inbox=inbox is not None and parent == inbox,
            ))
        return tuple(documents)

    def read(self, relative_path: str) -> str:
        return self._safe_path(relative_path).read_text(encoding="utf-8")

    def search(self, query: str) -> tuple[MemoryDocument, ...]:
        term = query.strip().casefold()
        if not term:
            return ()
        matches = []
        for document in self.documents():
            try:
                if term in self.read(document.relative_path).casefold():
                    matches.append(document)
            except (OSError, UnicodeError, ValueError):
                continue
        return tuple(matches)

    def areas(self) -> tuple[MemoryArea, ...]:
        """Top-level folders as areas, excluding the Inbox (shown on its own)."""
        inbox = self._inbox_folder(self.layout)
        counts: dict[str, int] = {}
        for document in self.documents():
            counts[document.category] = counts.get(document.category, 0) + 1
        return tuple(MemoryArea(folder, area_label(folder), counts.get(folder, 0))
                     for folder in self._top_level_folders() if folder != inbox)

    def inbox_documents(self) -> tuple[MemoryDocument, ...]:
        return tuple(document for document in self.documents() if document.is_inbox)

    def status(self) -> MemoryStatus:
        layout = self.layout
        root_exists = self.root is not None and self.root.is_dir()
        required = layout.required_folders
        existing = tuple(name for name in required if (self.root / name).is_dir()) if root_exists else ()
        missing = tuple(name for name in required if name not in existing)
        docs = self.documents()
        entry_exists = root_exists and layout.entry_file is not None and (self.root / layout.entry_file).is_file()
        primary_exists = (root_exists and layout.primary_context is not None
                          and (self.root / layout.primary_context).is_file())
        if layout.entry_file is None:
            recognized = root_exists
        else:
            recognized = root_exists and not missing and entry_exists
        return MemoryStatus(
            root_exists=root_exists,
            recognized=recognized,
            existing_folders=existing,
            missing_folders=missing,
            entry_exists=entry_exists,
            primary_context_exists=primary_exists,
            inbox_count=sum(document.is_inbox for document in docs),
            document_count=len(docs),
            configured=self.configured,
            layout=layout.name,
        )
