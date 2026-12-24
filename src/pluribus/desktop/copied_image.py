"""Read the image the user copied, however the IA's app put it on the clipboard (1.0).

Browsers copy a bitmap. Apps may copy the image file, the bytes in a format of their own, or only a
piece of page with the image inside or its address. The address is fetched only after a click, only
from the companies that make these IAs, and without any login.
"""

from __future__ import annotations

import base64
import binascii
import logging
import re
import urllib.parse
import urllib.request
from html import unescape
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QMimeData, Qt
from PySide6.QtGui import QImage

from pluribus.orchestration.session import MAX_IMAGE_BYTES

log = logging.getLogger(__name__)
MAX_SOURCE_BYTES = 60 * 1024 * 1024
FILE_TYPES = (".png", ".jpg", ".jpeg", ".jfif", ".webp", ".gif", ".bmp", ".tif", ".tiff")
FILE_FILTER = "Imagens (" + " ".join(f"*{suffix}" for suffix in FILE_TYPES) + ")"
HOSTS = ("googleusercontent.com", "gstatic.com", "oaiusercontent.com", "openai.com", "fbcdn.net", "meta.ai")
_KINDS = ((b"\x89PNG\r\n\x1a\n", "PNG"), (b"\xff\xd8\xff", "JPG"), (b"GIF8", "GIF"), (b"BM", "BMP"),
          (b"II*\x00", "TIFF"), (b"MM\x00*", "TIFF"))
_SOURCE = re.compile(r"<img\b[^>]*?\bsrc\s*=\s*(?:\"([^\"]+)\"|'([^']+)')", re.IGNORECASE)


def decode(data: bytes) -> QImage:
    """Only real pictures (by their first bytes), never SVG or documents."""
    kind = next((name for mark, name in _KINDS if data.startswith(mark)), None)
    if kind is None and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        kind = "WEBP"
    return QImage.fromData(data, kind) if kind is not None and len(data) <= MAX_SOURCE_BYTES else QImage()


def to_png(image: QImage) -> bytes | None:
    """PNG in the original size; a huge one is reduced, keeping its proportions."""
    while not image.isNull():
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        done = image.save(buffer, "PNG")
        buffer.close()
        if not done:
            return None
        if data.size() <= MAX_IMAGE_BYTES:
            return bytes(data.data())
        image = image.scaledToWidth(max(1, image.width() * 3 // 4), Qt.TransformationMode.SmoothTransformation)
    return None


def for_eyes(png: bytes, side: int = 1536) -> bytes:
    """A copy small enough to send to an IA that only has to look at it."""
    image = QImage.fromData(png, "PNG")
    if max(image.width(), image.height()) > side:
        image = image.scaled(side, side, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        return to_png(image) or png
    return png


def from_file(path: str) -> bytes | None:
    file = Path(path)
    try:
        if file.suffix.lower() not in FILE_TYPES or not file.is_file() or file.stat().st_size > MAX_SOURCE_BYTES:
            return None
        return to_png(decode(file.read_bytes()))
    except OSError:
        return None


def _sources(mime: QMimeData) -> list[str]:
    html = mime.html() if mime.hasHtml() else ""
    found = [unescape(a or b).strip() for a, b in _SOURCE.findall(html)]
    text = mime.text().strip() if mime.hasText() else ""
    return found + ([text] if text.startswith(("https://", "data:image/")) and " " not in text else [])


def read(mime: QMimeData | None) -> bytes | None:
    """The copied image as PNG, using only what is already on this PC."""
    if mime is None:
        return None
    if mime.hasImage():
        image = mime.imageData()
        png = to_png(image) if isinstance(image, QImage) else None
        if png is not None:
            return png
    for url in mime.urls() if mime.hasUrls() else ():
        if url.isLocalFile() and (png := from_file(url.toLocalFile())) is not None:
            return png
    for name in mime.formats():                      # "image/webp", "JFIF", "FileContents"...
        if not name.startswith("text/"):
            png = to_png(decode(bytes(mime.data(name).data())))
            if png is not None:
                return png
    for source in _sources(mime):
        if source.startswith("data:image/") and ";base64," in source:
            try:
                png = to_png(decode(base64.b64decode(urllib.parse.unquote(source.split(",", 1)[1]))))
            except (binascii.Error, ValueError):
                continue
            if png is not None:
                return png
    return None


def _trusted(address: str) -> bool:
    parts = urllib.parse.urlsplit(address)
    host = (parts.hostname or "").casefold()
    return parts.scheme == "https" and any(host == known or host.endswith("." + known) for known in HOSTS)


def address(mime: QMimeData | None) -> str:
    """Where the image is, when only its address was copied."""
    return next((source for source in _sources(mime) if _trusted(source)), "") if mime is not None else ""


class _SameHouse(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, file, code, message, headers, new):
        return super().redirect_request(request, file, code, message, headers, new) if _trusted(new) else None


def fetch(source: str, opener=None) -> bytes | None:
    """After the user's click: the picture at this address, or None."""
    if not _trusted(source):
        return None
    opener = opener or urllib.request.build_opener(_SameHouse)
    try:
        with opener.open(urllib.request.Request(source, headers={"User-Agent": "Mozilla/5.0"}), timeout=12) as answer:
            data = answer.read(MAX_SOURCE_BYTES + 1)
    except (OSError, ValueError) as error:
        log.warning("Imagem copiada não pôde ser buscada (%s)", type(error).__name__)
        return None
    return to_png(decode(data))


def note_formats(mime: QMimeData | None) -> None:
    """Names of the formats only, never what was copied: helps to support one more app."""
    log.warning("Cópia sem imagem reconhecida. Formatos: %s", ", ".join(mime.formats())[:600] if mime is not None else "nenhum")
