"""Text of a file the user attaches (1.0). Read on this PC; nothing is sent from here."""

from __future__ import annotations

import re
import zipfile
from html import unescape
from pathlib import Path

MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_TEXT_CHARS = 60_000
TEXT_SUFFIXES = frozenset(".md .txt .csv .tsv .json .py .js .ts .html .css .xml .yaml .yml .toml .sql .log .ini "
                          ".qml .java .c .h .cpp .cs .go .rs .rb .php .sh .ps1 .bat .r".split())
FILTER = ("Documentos (*.pdf *.docx " + " ".join(f"*{suffix}" for suffix in sorted(TEXT_SUFFIXES)) + ")")


class AttachmentError(RuntimeError):
    pass


def _docx(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            info = archive.getinfo("word/document.xml")
            if info.file_size > MAX_FILE_BYTES * 2:
                raise AttachmentError(f"'{path.name}' é grande demais.")
            xml = archive.read(info).decode("utf-8")
    except (OSError, KeyError, zipfile.BadZipFile, UnicodeDecodeError):
        raise AttachmentError(f"Não foi possível ler '{path.name}'.") from None
    xml = re.sub(r"<w:tab\b[^>]*/>", "\t", re.sub(r"</w:p>|<w:br\b[^>]*/>", "\n", xml))
    return unescape(re.sub(r"<[^>]+>", "", xml))


def _pdf(path: Path) -> str:
    from PySide6.QtPdf import QPdfDocument
    document = QPdfDocument()
    if document.load(str(path)) != QPdfDocument.Error.None_:
        raise AttachmentError(f"Não foi possível abrir o PDF '{path.name}'.")
    try:
        return "\n\n".join(document.getAllText(page).text() for page in range(document.pageCount()))
    finally:
        document.close()


def read_attachment(path: str | Path) -> tuple[str, str]:
    """(name, text). Says why when a file cannot be used, instead of sending something incomplete."""
    path = Path(path)
    try:
        size = path.stat().st_size
    except OSError:
        raise AttachmentError(f"Não encontrei '{path.name}'.") from None
    if size > MAX_FILE_BYTES:
        raise AttachmentError(f"'{path.name}' passa de 25 MB.")
    suffix = path.suffix.lower()
    if suffix == ".docx":
        text = _docx(path)
    elif suffix == ".pdf":
        text = _pdf(path)
    elif suffix in TEXT_SUFFIXES:
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1252", "replace")
    else:
        raise AttachmentError(f"O Pluribus ainda não lê arquivos '{suffix or 'sem extensão'}'. "
                              "Use texto, Markdown, CSV, código, PDF ou Word.")
    text = text.replace("\r\n", "\n").replace("\x00", "").strip()
    if not text:
        raise AttachmentError(f"'{path.name}' não tem texto (pode ser um PDF digitalizado).")
    if len(text) > MAX_TEXT_CHARS:
        raise AttachmentError(f"'{path.name}' tem texto demais ({len(text):,} caracteres; o limite é "
                              f"{MAX_TEXT_CHARS:,}).".replace(",", "."))
    return path.name, text


def as_material(attachments) -> str:
    return "".join(f"\n\n<<< anexo {name}\n{text}\n>>>" for name, text in attachments)
