"""A web page inside a delivery (1.0): find it, and put the images of the demand in it. Pure text work."""

from __future__ import annotations

import base64
import re
from typing import Mapping

_FENCE = re.compile(r"(?<!`)`{3,}+([A-Za-z]*)[^\n`]*\n(.*?)```", re.DOTALL)
_DOCUMENT = re.compile(r"(?:<!doctype\s+html|<html[\s>]).*", re.IGNORECASE | re.DOTALL)
_IMAGE = re.compile(r"(?:\./)?imagem-([A-Za-z0-9_-]+)\.png")


def _document(text: str) -> str | None:
    match = _DOCUMENT.search(text)
    if match is None:
        return None
    page = match.group(0)
    end = page.casefold().rfind("</html>")
    return page[:end + 7] if end >= 0 else page       # without the end it was cut, and browsers still show it


def _with_parts(page: str, styles: list[str], scripts: list[str]) -> str:
    """CSS and JavaScript that came in blocks of their own go inside the page."""
    for tag, parts, before in (("style", styles, "</head>"), ("script", scripts, "</body>")):
        if parts:
            block = f"<{tag}>\n" + "\n".join(parts) + f"\n</{tag}>\n"
            at = page.casefold().rfind(before)
            page = page + block if at < 0 else page[:at] + block + page[at:]
    return page


def find_page(text: str) -> str | None:
    """The page of a delivery, ready to run, or None when the delivery is not a page."""
    if type(text) is not str:
        return None
    blocks = [(language.casefold(), body) for language, body in _FENCE.findall(text)]
    pages = [page for _, body in blocks if (page := _document(body))]
    # A piece of HTML counts only when it is the delivery, and not an example in the middle of a text.
    pages = pages or [body for language, body in blocks if language == "html" and len(body) >= 0.6 * len(text)]
    if pages:
        return _with_parts(pages[0], [body for language, body in blocks if language == "css"],
                           [body for language, body in blocks if language in ("js", "javascript")])
    return _document(text) if not blocks or len(_document(text) or "") > 0.6 * len(text) else None


def page_title(page: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title>", page, re.IGNORECASE | re.DOTALL)
    return " ".join(match.group(1).split())[:80] if match else ""


def with_images(page: str, images: Mapping[str, bytes]) -> str:
    """One file that carries its images, to save or send."""
    def swap(match: re.Match) -> str:
        png = images.get(match.group(1))
        return match.group(0) if png is None else "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    return _IMAGE.sub(swap, page)


# ----- a site of several files ---------------------------------------------------------------------------

_FILE_MARK = re.compile(r"^[ \t]*===[ \t]*arquivo:[ \t]*(.+?)[ \t]*===[ \t]*$", re.IGNORECASE | re.MULTILINE)
SITE_TYPES = (".html", ".htm", ".css", ".js", ".mjs", ".json", ".svg", ".txt", ".md")
MAX_FILES = 40
_PART = re.compile(r"[^\W_][\w .-]*")
_RESERVED = {"con", "prn", "aux", "nul", *(f"{name}{n}" for name in ("com", "lpt") for n in range(1, 10))}


def safe_name(name: str) -> str | None:
    """A relative path that is harmless on any PC, or None. The names come from an IA."""
    path = name.strip().strip("`\"'").replace("\\", "/").removeprefix("./")
    parts = path.split("/")
    if len(path) > 120 or len(parts) > 5 or not path.lower().endswith(SITE_TYPES):
        return None
    if any(not _PART.fullmatch(part) or part[-1] in ". " or part.split(".")[0].lower() in _RESERVED for part in parts):
        return None
    return path


def _unfenced(body: str) -> str:
    match = re.fullmatch(r"\s*```[A-Za-z]*[^\n]*\n(.*?)\n?```\s*", body, re.DOTALL)
    return (match.group(1) if match else body.strip("\n")) + "\n"


def find_site(text: str) -> dict[str, str] | None:
    """{path: content} with an index.html, or None when the delivery is not a site."""
    if type(text) is not str:
        return None
    pieces = _FILE_MARK.split(text)
    files: dict[str, str] = {}
    for name, body in zip(pieces[1::2], pieces[2::2]):
        path = safe_name(name)
        if path is not None and len(files) < MAX_FILES:
            files[path] = _unfenced(body)
    pages = [path for path in files if path.lower().endswith((".html", ".htm"))]
    if pages:
        if "index.html" not in files:
            files["index.html"] = files[min(pages, key=lambda path: path.count("/"))]
        return files
    page = find_page(text)
    return None if page is None else {"index.html": page}


def site_title(files: Mapping[str, str]) -> str:
    return page_title(files["index.html"])
