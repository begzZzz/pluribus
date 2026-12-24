"""0.7d: build the Claude Desktop extension file (.mcpb) for this PC.

The user installs it in Claude Desktop (double click, or Configurações >
Extensões > Avançado). Pluribus never edits Claude Desktop's own configuration.

The extension runs with this PC's Python (the one Pluribus runs with), so the
file is made for this PC only and carries no code of its own besides a tiny
entry point. Nothing about the memory goes into it.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pluribus
from pluribus.mcp_extension.server import (
    CONSULTAR_DESCRIPTION, DEMANDA_DESCRIPTION, PEDIDO_DESCRIPTION, RESPONDER_DESCRIPTION, SALVAR_DESCRIPTION,
)

MANIFEST_VERSION = "0.3"
EXTENSION_VERSION = "0.7.0"
FILE_STEM = "Pluribus para Claude Desktop"
ENTRY_POINT = "server/main.py"
ENTRY_SOURCE = (
    '"""Started by Claude Desktop: the Pluribus extension (local MCP, stdio)."""\n'
    "from pluribus.mcp_extension.server import main\n\n"
    "main()\n"
)
CHECK_TIMEOUT_S = 60


class PackageError(RuntimeError):
    """Message for the user; nothing was written."""


def console_python(executable: str | None = None) -> Path:
    """The console Python next to the one running Pluribus (pythonw.exe has no stdio for MCP)."""
    path = Path(executable or sys.executable)
    if path.name.lower() == "pythonw.exe":
        candidate = path.with_name("python.exe")
        if candidate.exists():
            return candidate
    return path


def source_root() -> Path:
    """The folder that holds the pluribus package (src/ of the project)."""
    return Path(pluribus.__file__).resolve().parent.parent


def manifest(python: Path, src: Path) -> dict:
    return {
        "manifest_version": MANIFEST_VERSION,
        "name": "pluribus",
        "display_name": "Pluribus",
        "version": EXTENSION_VERSION,
        "description": "Pega no Pluribus o pedido que você aprovou e devolve a resposta do Claude.",
        "long_description": (
            "O Pluribus organiza um time de IAs no seu PC. Esta extensão só entrega ao Claude o pedido que "
            "você aprovou e liberou no Pluribus, e devolve a resposta. Ela não lê a sua memória e não acessa "
            "a internet. O Pluribus precisa estar aberto neste PC."
        ),
        "author": {"name": "begzzZ"},
        "server": {
            "type": "python",
            "entry_point": ENTRY_POINT,
            "mcp_config": {
                "command": str(python),
                "args": ["${__dirname}/" + ENTRY_POINT],
                "env": {"PYTHONPATH": str(src), "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"},
            },
        },
        "tools": [
            {"name": "pluribus_pedido", "description": PEDIDO_DESCRIPTION},
            {"name": "pluribus_responder", "description": RESPONDER_DESCRIPTION},
            {"name": "pluribus_consultar_cerebro", "description": CONSULTAR_DESCRIPTION},
            {"name": "pluribus_salvar_no_cerebro", "description": SALVAR_DESCRIPTION},
            {"name": "pluribus_criar_demanda", "description": DEMANDA_DESCRIPTION},
        ],
        "compatibility": {"platforms": ["win32"], "runtimes": {"python": ">=3.12"}},
    }


def check_python(python: Path, src: Path) -> None:
    """Fail-closed: the file is only made if this Python can really start the extension."""
    if not python.is_file():
        raise PackageError("Não encontrei o Python deste PC para a extensão.")
    env = {**os.environ, "PYTHONPATH": str(src), "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        done = subprocess.run([str(python), "-c", "import mcp, pluribus.mcp_extension.server"],
                              capture_output=True, timeout=CHECK_TIMEOUT_S, env=env,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        raise PackageError("O Python deste PC não conseguiu abrir a extensão.") from None
    if done.returncode != 0:
        raise PackageError("O Python deste PC não tem o que a extensão precisa (pacote mcp). "
                           "Reinstale o Pluribus e tente de novo.")


def _free_name(folder: Path) -> Path:
    candidate = folder / f"{FILE_STEM}.mcpb"
    number = 2
    while candidate.exists():
        candidate = folder / f"{FILE_STEM} ({number}).mcpb"
        number += 1
    return candidate


def build_mcpb(folder: Path | str, python: Path | None = None, src: Path | None = None) -> Path:
    """Write a new .mcpb in the folder the user chose; never overwrites a file."""
    folder = Path(folder)
    if not folder.is_dir():
        raise PackageError("Escolha uma pasta que exista.")
    python = python or console_python()
    src = src or source_root()
    check_python(python, src)
    data = json.dumps(manifest(python, src), ensure_ascii=False, indent=2).encode("utf-8")
    target = _free_name(folder)
    try:
        with open(target, "xb") as stream, zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", data)
            archive.writestr(ENTRY_POINT, ENTRY_SOURCE.encode("utf-8"))
    except FileExistsError:
        raise PackageError("Já existe um arquivo com esse nome. Tente de novo.") from None
    except OSError:
        try:
            target.unlink()
        except OSError:
            pass
        raise PackageError("Não foi possível gravar o arquivo nessa pasta.") from None
    return target
