"""Integrar IAs (0.8): the canvas workspace for advanced users (terminals, notes, the demand map)."""

from .workspace import (
    MAX_BLOCKS, Block, BlockKind, CliHint, InMemoryWorkspaceStore, LibraryLoad, NamedWorkspace,
    Viewport, Workspace, WorkspaceError, WorkspaceLibrary, WorkspaceLoad, WorkspaceStore, default_workspace_path, workspace_from_dict,
)

__all__ = [
    "MAX_BLOCKS", "Block", "BlockKind", "CliHint", "InMemoryWorkspaceStore", "LibraryLoad",
    "NamedWorkspace", "Viewport", "Workspace", "WorkspaceError", "WorkspaceLibrary", "WorkspaceLoad", "WorkspaceStore", "default_workspace_path", "workspace_from_dict",
]
