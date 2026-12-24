"""0.8b: the "Integrar IAs" workspace layout and its file."""

import json
import math

import pytest

from pluribus.advanced.workspace import (
    MAX_BLOCKS, Block, BlockKind, CliHint, InMemoryWorkspaceStore, NamedWorkspace, Workspace, WorkspaceError,
    WorkspaceLibrary, WorkspaceStore, library_from_dict,
    default_workspace_path, workspace_from_dict,
)
from pluribus.advanced.workspace import MAX_SIZE, MIN_HEIGHT, MIN_WIDTH, MIN_ZOOM

HOME = "C:\\Users\\alguem\\projeto"


def test_add_blocks_with_defaults_and_sequential_ids():
    ws, terminal = Workspace().add(BlockKind.TERMINAL, 10, 20, folder=HOME, cli=CliHint.CLAUDE)
    ws, note = ws.add(BlockKind.NOTE, 0, 0)
    assert (terminal.block_id, note.block_id) == ("b1", "b2")
    assert terminal.title == "Terminal" and terminal.cli is CliHint.CLAUDE and terminal.folder == HOME
    assert (note.width, note.height) == (280.0, 200.0)
    ws = ws.remove("b1")
    ws, again = ws.add(BlockKind.NOTE, 0, 0)
    assert again.block_id == "b3"  # ids are not reused while later ones exist


def test_changes_return_new_workspaces():
    ws, block = Workspace().add(BlockKind.NOTE, 0, 0)
    moved = ws.move(block.block_id, 50, 60)
    assert ws.block("b1").x == 0 and moved.block("b1").x == 50
    renamed = moved.rename("b1", "  Ideias  ")
    assert renamed.block("b1").title == "Ideias"
    noted = renamed.set_note_text("b1", "lembrar do prazo")
    assert noted.block("b1").text == "lembrar do prazo"


def test_resize_is_clamped():
    ws, block = Workspace().add(BlockKind.TERMINAL, 0, 0)
    small = ws.resize("b1", 10, 10).block("b1")
    big = ws.resize("b1", 99999, 99999).block("b1")
    assert (small.width, small.height) == (MIN_WIDTH, MIN_HEIGHT)
    assert (big.width, big.height) == (MAX_SIZE, MAX_SIZE)


def test_bring_to_front_reorders():
    ws, _ = Workspace().add(BlockKind.NOTE, 0, 0)
    ws, _ = ws.add(BlockKind.NOTE, 0, 0)
    assert [block.block_id for block in ws.bring_to_front("b1").blocks] == ["b2", "b1"]


@pytest.mark.parametrize("change", [
    lambda ws: ws.add(BlockKind.DEMAND, 0, 0),                       # second demand block
    lambda ws: ws.set_note_text("b1", "texto"),                       # text only on notes
    lambda ws: ws.set_terminal("b2", HOME, CliHint.CODEX),            # folder only on terminals
    lambda ws: ws.set_terminal("b1", "relativo\\pasta", CliHint.NONE),  # folder must be absolute
    lambda ws: ws.move("b1", math.nan, 0),
    lambda ws: ws.move("b1", 1e9, 0),
    lambda ws: ws.rename("b1", ""),
    lambda ws: ws.rename("b1", "x" * 81),
    lambda ws: ws.move("b99", 0, 0),
])
def test_invalid_changes_are_refused(change):
    ws, _ = Workspace().add(BlockKind.TERMINAL, 0, 0)
    ws, _ = ws.add(BlockKind.NOTE, 0, 0)
    ws, _ = ws.add(BlockKind.DEMAND, 0, 0)
    with pytest.raises(WorkspaceError):
        change(ws)


def test_block_limit():
    ws = Workspace()
    for _ in range(MAX_BLOCKS):
        ws, _ = ws.add(BlockKind.NOTE, 0, 0)
    with pytest.raises(WorkspaceError):
        ws.add(BlockKind.NOTE, 0, 0)


def test_viewport_zoom_is_clamped():
    ws = Workspace().with_viewport(0.01, 5, 6)
    assert ws.viewport.zoom == MIN_ZOOM and (ws.viewport.x, ws.viewport.y) == (5.0, 6.0)


def test_store_round_trip(tmp_path):
    store = WorkspaceStore(tmp_path / "Pluribus" / "workspace.json")
    assert store.load().workspace == Workspace() and store.load().problems == ()
    ws, _ = Workspace().add(BlockKind.TERMINAL, 1, 2, folder=HOME, cli=CliHint.ANTIGRAVITY)
    ws, _ = ws.add(BlockKind.NOTE, 3, 4)
    ws = ws.set_note_text("b2", "Acentuação ok").with_viewport(1.5, -10, 20)
    store.save(_library(ws))
    loaded = store.load()
    assert loaded.problems == () and loaded.workspace == ws
    assert list(tmp_path.joinpath("Pluribus").iterdir()) == [store.path]  # no temporary files left behind


def test_saved_file_holds_layout_only(tmp_path):
    store = WorkspaceStore(tmp_path / "workspace.json")
    ws, _ = Workspace().add(BlockKind.TERMINAL, 0, 0, folder=HOME)
    store.save(_library(ws))
    raw = json.loads(store.path.read_text(encoding="utf-8"))
    assert set(raw) == {"schema_version", "active", "workspaces"}
    assert set(raw["workspaces"][0]) == {"id", "name", "blocks", "viewport"}
    assert set(raw["workspaces"][0]["blocks"][0]) == {"id", "kind", "x", "y", "width", "height", "title", "folder", "cli", "text"}


def test_damaged_file_loads_empty_and_is_kept_aside_on_save(tmp_path):
    path = tmp_path / "workspace.json"
    path.write_text("{ quebrado", encoding="utf-8")
    store = WorkspaceStore(path)
    loaded = store.load()
    assert loaded.workspace == Workspace() and loaded.problems == ("invalid_json",)
    store.save(WorkspaceLibrary())
    assert (tmp_path / "workspace.json.invalid").read_text(encoding="utf-8") == "{ quebrado"


def test_bad_blocks_are_dropped_one_by_one():
    good = {"id": "b1", "kind": "nota", "x": 0, "y": 0, "width": 300, "height": 200, "title": "Ok", "text": "a"}
    raw = {"schema_version": 1, "viewport": {"zoom": 9}, "blocks": [
        good,
        {**good, "id": "b1"},                                        # duplicate id
        {**good, "id": "b2", "kind": "janela"},                      # unknown kind
        {**good, "id": "b3", "x": "longe"},                          # not a number
        {**good, "id": "b4", "kind": "terminal", "text": ""},        # fine
        {**good, "id": "b5", "kind": "nota", "folder": HOME},        # folder on a note
        {"id": "b6", "kind": "demanda", "x": 0, "y": 0, "width": 900, "height": 400, "title": "D"},
        {"id": "b7", "kind": "demanda", "x": 0, "y": 0, "width": 900, "height": 400, "title": "D"},  # second demand
        "texto solto",
    ]}
    loaded = workspace_from_dict(raw)
    assert [block.block_id for block in loaded.workspace.blocks] == ["b1", "b4", "b6"]
    assert loaded.problems.count("invalid_block") == 6
    assert "invalid_viewport" in loaded.problems and loaded.workspace.viewport.zoom == 1.0


def test_newer_schema_is_reported():
    assert "unsupported_version" in workspace_from_dict({"schema_version": 99, "blocks": []}).problems


def test_default_path_is_under_appdata(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert default_workspace_path() == tmp_path / "Pluribus" / "workspace.json"


def test_in_memory_store_touches_no_file():
    store = InMemoryWorkspaceStore()
    ws, _ = Workspace().add(BlockKind.NOTE, 0, 0)
    store.save(_library(ws))
    assert store.load().workspace == ws
    with pytest.raises(TypeError):
        store.save({"blocks": []})


def test_block_rejects_bad_ids_and_kinds():
    with pytest.raises(WorkspaceError):
        Block("x1", BlockKind.NOTE, 0, 0, 300, 200, "Nota")
    with pytest.raises(WorkspaceError):
        Block("b1", "nota", 0, 0, 300, 200, "Nota")


# ----- several workspaces with a name -----------------------------------------------------------

def _library(workspace):
    return WorkspaceLibrary((NamedWorkspace("w1", "Principal", workspace),))


def test_library_creates_switches_renames_and_deletes():
    library = WorkspaceLibrary()
    assert [entry.name for entry in library.entries] == ["Principal"]
    library = library.create()
    assert library.active_id == "w2" and library.entry("w2").name == "Workspace 2"
    library = library.rename("w2", "  Estudos   2026 ").create("Loja")
    assert [entry.name for entry in library.entries] == ["Principal", "Estudos 2026", "Loja"]
    for bad in ("loja", "", "   ", "x" * 41, None):
        with pytest.raises(WorkspaceError):
            library.rename("w2", bad)
    assert library.switch("w1").active_id == "w1"
    with pytest.raises(WorkspaceError):
        library.switch("w9")
    library = library.delete("w3")
    assert library.active_id == "w2"                       # the neighbour comes to the screen
    library = library.delete("w1")
    with pytest.raises(WorkspaceError):
        library.delete("w2")                               # never without a workspace


def test_block_ids_are_unique_across_workspaces():
    library = WorkspaceLibrary()
    first, block = library.active.add(BlockKind.NOTE, 0, 0, block_id=library.next_block_id())
    library = library.with_workspace("w1", first).create()
    assert library.next_block_id() == "b2" and library.owner_of("b1") == "w1" and library.owner_of("b7") is None
    with pytest.raises(WorkspaceError):
        library.with_workspace("w2", first)


def test_the_old_file_opens_as_one_workspace_and_is_saved_in_the_new_format(tmp_path):
    ws, _ = Workspace().add(BlockKind.TERMINAL, 5, 6)
    path = tmp_path / "workspace.json"
    path.write_text(json.dumps({"schema_version": 1, **ws.with_viewport(0.83, 1, 2).to_dict()}), encoding="utf-8")
    store = WorkspaceStore(path)
    loaded = store.load()
    assert loaded.problems == () and loaded.library.entries[0].name == "Principal"
    assert loaded.workspace.blocks == ws.blocks and loaded.workspace.viewport.zoom == 0.83
    library = loaded.library.create("Estudos")
    store.save(library)
    assert store.load().library == library and store.load().library.active_id == "w2"


def test_damaged_workspaces_are_left_out_and_the_others_kept():
    good, _ = Workspace().add(BlockKind.NOTE, 0, 0)
    raw = {"schema_version": 2, "active": "w9", "workspaces": [
        {"id": "w1", "name": "Bom", **good.to_dict()}, {"id": "w1", "name": "Id repetido"}, "lixo",
        {"id": "w3", "name": ""}, {"id": "w4", "name": "Bloco repetido", **good.to_dict()}]}
    loaded = library_from_dict(raw)
    assert [entry.name for entry in loaded.library.entries] == ["Bom", "Bloco repetido"]
    assert loaded.library.active_id == "w1" and loaded.library.entry("w4").workspace.blocks == ()
    assert loaded.problems.count("invalid_workspace") == 3 and "invalid_block" in loaded.problems
    assert library_from_dict({"schema_version": 2, "workspaces": []}).library == WorkspaceLibrary()
