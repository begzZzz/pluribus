"""The folder the demands and the terminals share (1.0): projects, delivered images and pages to run.

Everything is inside the folder where the terminals open. Nothing that exists is overwritten.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Mapping

PROJECTS, IMAGES = "projetos", "imagens"
WEB = (".html", ".htm", ".css", ".js", ".mjs")
_SKIP = {"node_modules", "__pycache__", "venv"}
MAX_SCAN = 6_000


def slug(title: str) -> str:
    plain = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:40].strip("-") or "projeto"


def new_folder(parent: Path, name: str) -> Path:
    """parent/name, or name-2, name-3... Never one that exists."""
    parent.mkdir(parents=True, exist_ok=True)
    for number in range(1, 1000):
        folder = parent / (name if number == 1 else f"{name}-{number}")
        try:
            folder.mkdir()
            return folder
        except FileExistsError:
            continue
    raise FileExistsError(name)


def write_files(folder: Path, files: Mapping[str, str], images: Mapping[str, bytes]) -> None:
    for name, content in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
    for key, png in images.items():
        (folder / f"imagem-{key}.png").write_bytes(png)


def save_project(root: Path, title: str, demand: str, artifact: str, files: Mapping[str, str] | None,
                 images: Mapping[str, bytes]) -> Path:
    """The delivery of a demand as a project any terminal can go on with."""
    folder = new_folder(root / PROJECTS, slug(title))
    write_files(folder, files if files else {"entrega.md": artifact.strip() + "\n"}, images)
    names = sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file())
    listed = "\n".join(f"- `{name}`" for name in names)
    (folder / "PROJETO.md").write_text(
        f"# {title}\n\nEntrega de uma demanda do Pluribus, feita por um time de IAs. Continue a partir destes arquivos.\n\n"
        f"## O que o usuário pediu\n\n{demand.strip()}\n\n## Arquivos\n\n{listed}\n", encoding="utf-8", newline="\n")
    return folder


def save_image(root: Path, png: bytes) -> Path:
    folder = root / IMAGES
    folder.mkdir(parents=True, exist_ok=True)
    for number in range(1, 10_000):
        path = folder / f"imagem-{number}.png"
        try:
            with path.open("xb") as file:
                file.write(png)
            return path
        except FileExistsError:
            continue
    raise FileExistsError(IMAGES)


def inside(root: Path, path: Path) -> Path | None:
    """The real path when it is inside the folder of the terminals (links are followed first)."""
    try:
        root, path = root.resolve(), path.resolve()
    except OSError:
        return None
    return path if path == root or root in path.parents else None


def page_at(root: Path, path: Path) -> tuple[Path, str] | None:
    """(folder of the site, first page) for a folder or an .html inside the folder of the terminals."""
    found = inside(root, path)
    if found is None:
        return None
    if found.is_dir():
        found = found / "index.html"
    return (found.parent, found.name) if found.is_file() and found.suffix.lower() in (".html", ".htm") else None


def latest_page(root: Path) -> tuple[Path, str] | None:
    """The site somebody has just worked on: where the newest page, style or script is."""
    root, files, folders, seen = root.resolve(), [], [root], 0
    while folders and seen < MAX_SCAN:
        try:
            entries = list(folders.pop().iterdir())
        except OSError:
            continue
        for entry in entries:
            seen += 1
            if entry.name.startswith(".") or entry.name in _SKIP or entry.is_symlink():
                continue
            if entry.is_dir():
                folders.append(entry)
            elif entry.suffix.lower() in WEB:
                files.append(entry)
    for newest in sorted(files, key=lambda file: file.stat().st_mtime, reverse=True):
        # The outermost folder with an index.html is the site; the folder of the terminals only for its own files.
        homes = [folder for folder in (newest.parent, *newest.parent.parents)
                 if root in folder.parents and (folder / "index.html").is_file()]
        if homes:
            return homes[-1], "index.html"
        if newest.parent == root and (root / "index.html").is_file():
            return root, "index.html"
        if newest.suffix.lower() in (".html", ".htm"):
            return newest.parent, newest.name
    return None
