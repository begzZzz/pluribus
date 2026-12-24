"""The page a demand produced, running inside Pluribus (1.0).

The page was written by an IA, so it runs isolated: an in-memory profile (no cookies, nothing kept),
served from an address of its own that can only see the files of that site. It cannot read anything
else, open other addresses, download or ask for the camera; the internet stays off until the user
turns it on in this window (for fonts or libraries).

Blocking the requests of a page is not enough: a browser also opens connections that are not requests (a
"preconnect" hint, WebRTC, WebTransport), and each one could carry something out in its address. So the engine
itself has no way out while the internet is off: its proxy leads nowhere, and WebRTC may only use the proxy.
"""

from __future__ import annotations

import ipaddress
import os
from pathlib import Path
from typing import Callable, Mapping

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt, QUrl, Signal
from PySide6.QtNetwork import QNetworkProxy
from PySide6.QtWebEngineCore import (
    QWebEnginePage, QWebEngineProfile, QWebEngineScript, QWebEngineSettings, QWebEngineUrlRequestInterceptor, QWebEngineUrlScheme,
    QWebEngineUrlSchemeHandler,
)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from pluribus.desktop.projects import inside

SCHEME = b"pluribus-pagina"
HOME = QUrl("pluribus-pagina://site/")
WIDTHS = (("Computador", 0), ("Tablet", 820), ("Celular", 390))


_FLAGS = "QTWEBENGINE_CHROMIUM_FLAGS"
_ONLY_PROXY = "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"
# The proxy does not cover the addresses of this PC, and the pages have nothing to do there or in the local network, in any case.
_NO_HOUSE = "--host-resolver-rules=" + ",".join(f"MAP {host} ~NOTFOUND" for host in (
    "localhost", "*.localhost", "127.*", "0.0.0.0", "[::1]", "[::]", "[::ffff:*", "10.*", "192.168.*", "169.254.*",
    *(f"172.{n}.*" for n in range(16, 32)), "[fe80:*", "[fc*", "[fd*", "*.local", "*.lan", "*.internal", "*.home.arpa"))
_NOWHERE = QNetworkProxy(QNetworkProxy.ProxyType.HttpProxy, "127.0.0.1", 9)     # a port of this PC where nobody answers
_online: set[int] = set()        # the windows where the user turned the internet on


def _way_out(window: int, on: bool) -> None:
    """Nothing else in Pluribus uses the network of Qt, so this is only about the pages."""
    (_online.add if on else _online.discard)(window)
    QNetworkProxy.setApplicationProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy) if _online else _NOWHERE)


def register() -> None:
    """The address of the pages. Qt accepts it only before the QApplication exists."""
    if _ONLY_PROXY not in os.environ.get(_FLAGS, ""):
        os.environ[_FLAGS] = f"{os.environ.get(_FLAGS, '')} {_ONLY_PROXY} \"{_NO_HOUSE}\"".strip()
    _way_out(0, False)
    if QWebEngineUrlScheme.schemeByName(QByteArray(SCHEME)).name() == SCHEME:
        return
    scheme = QWebEngineUrlScheme(QByteArray(SCHEME))
    scheme.setSyntax(QWebEngineUrlScheme.Syntax.Host)
    scheme.setFlags(QWebEngineUrlScheme.Flag.SecureScheme | QWebEngineUrlScheme.Flag.CorsEnabled)
    QWebEngineUrlScheme.registerScheme(scheme)


TYPES = {
    ".html": "text/html;charset=utf-8", ".htm": "text/html;charset=utf-8", ".css": "text/css;charset=utf-8",
    ".js": "text/javascript;charset=utf-8", ".mjs": "text/javascript;charset=utf-8", ".json": "application/json",
    ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
    ".gif": "image/gif", ".ico": "image/x-icon", ".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf",
    ".mp3": "audio/mpeg", ".mp4": "video/mp4", ".webm": "video/webm", ".wasm": "application/wasm",
    ".txt": "text/plain;charset=utf-8", ".md": "text/plain;charset=utf-8", ".xml": "text/xml",
}
MAX_FILE_BYTES = 60 * 1024 * 1024
Reader = Callable[[str], "bytes | None"]


def memory_site(files: Mapping[str, str], images: Mapping[str, bytes]) -> Reader:
    """The files of a delivery; nothing else exists at this address."""
    known = {name: content.encode("utf-8") for name, content in files.items()}
    known.update({f"imagem-{key}.png": png for key, png in images.items()})
    return known.get


def folder_site(root: Path) -> Reader:
    """The files of one folder as they are now, and nothing outside it (nor hidden files)."""
    def read(name: str) -> bytes | None:
        if any(part.startswith(".") for part in name.split("/")):
            return None
        path = inside(root, root / name)
        try:
            return path.read_bytes() if path is not None and path.is_file() and path.stat().st_size <= MAX_FILE_BYTES else None
        except OSError:
            return None
    return read


# A second lock on the same door, for each page and each frame in it. No page made here needs a video call.
_NO_CALLS = """(() => { for (const name of ["RTCPeerConnection", "webkitRTCPeerConnection", "RTCDataChannel", "WebTransport"])
  try { Object.defineProperty(window, name, {value: undefined, configurable: false, writable: false}) } catch (e) {} })()"""


class _Files(QWebEngineUrlSchemeHandler):
    def __init__(self, read: Reader, parent=None) -> None:
        super().__init__(parent)
        self._read = read

    def requestStarted(self, job) -> None:  # noqa: N802 (Qt API)
        url = job.requestUrl()
        name = url.path(QUrl.ComponentFormattingOption.FullyDecoded).lstrip("/")
        if name == "" or name.endswith("/"):
            name += "index.html"
        kind = TYPES.get("." + name.rsplit(".", 1)[-1].lower())
        data = self._read(name) if kind is not None and url.host() == "site" else None
        if data is None:
            job.fail(job.Error.UrlNotFound)
            return
        body = QBuffer(job)
        body.setData(QByteArray(data))
        body.open(QIODevice.OpenModeFlag.ReadOnly)
        job.reply(QByteArray(kind.encode("ascii")), body)


def _of_the_house(host: str) -> bool:
    """This PC and the devices of the local network: a page has nothing to do there, even with the internet on."""
    host = host.casefold().strip("[]").rstrip(".")
    try:
        return not ipaddress.ip_address(host).is_global
    except ValueError:
        return "." not in host or host.endswith((".localhost", ".local", ".lan", ".home", ".internal", ".home.arpa"))


class _Gate(QWebEngineUrlRequestInterceptor):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.internet = False

    def interceptRequest(self, info) -> None:  # noqa: N802 (Qt API)
        scheme = info.requestUrl().scheme()
        info.block(not (scheme in (SCHEME.decode(), "data", "blob")
                        or self.internet and scheme == "https" and not _of_the_house(info.requestUrl().host())))


class _Page(QWebEnginePage):
    def __init__(self, profile, tell: Callable[[str], None], parent=None) -> None:
        super().__init__(profile, parent)
        self._tell = tell

    def acceptNavigationRequest(self, url, kind, main_frame) -> bool:  # noqa: N802 (Qt API)
        if url.scheme() == SCHEME.decode() and url.host() == "site" or url.scheme() in ("about", "blob", "data") and not main_frame:
            return True
        self._tell(f"Link para fora da página, não aberto aqui: {url.toDisplayString()[:120]}")
        return False

    def javaScriptConsoleMessage(self, level, message, line, source) -> None:  # noqa: N802 (Qt API)
        if level == QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel:
            self._tell(f"A página tem um erro (linha {line}): {message[:160]}")


class SitePreview(QWidget):
    closed = Signal()

    def __init__(self, title: str, read: Reader, keep_label: str, keep: Callable[[], str], home: str = "index.html",
                 parent=None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(f"{title or 'Página'} · prévia do Pluribus")
        self.setStyleSheet("QWidget { background: #0f0a1a; color: #f3edff; font-family: 'Segoe UI'; font-size: 14px }"
                           "QPushButton { background: #1e1433; border: 1px solid #3b2a63; border-radius: 10px; padding: 7px 14px }"
                           "QPushButton:hover { background: #2a1c49 } QPushButton:checked { background: #6d28d9 }"
                           "QCheckBox::indicator { width: 18px; height: 18px; border: 2px solid #8b5cf6; border-radius: 5px }"
                           "QCheckBox::indicator:checked { background: #8b5cf6 }")
        self._keep, self._home = keep, QUrl(HOME)
        self._home.setPath("/" + home)
        self.resize(1200, 820)
        _way_out(id(self), False)
        profile = QWebEngineProfile(self)                # no name: nothing goes to the disk
        self._files = _Files(read, self)
        self.gate = _Gate(self)
        script = QWebEngineScript()
        script.setSourceCode(_NO_CALLS)
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setRunsOnSubFrames(True)
        profile.scripts().insert(script)
        profile.installUrlSchemeHandler(QByteArray(SCHEME), self._files)
        profile.setUrlRequestInterceptor(self.gate)
        self.view = QWebEngineView(self)
        self.page = _Page(profile, self._tell, self.view)
        settings = self.page.settings()
        for attribute in (QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls,
                          QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls,
                          QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard,
                          QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows,
                          QWebEngineSettings.WebAttribute.ScreenCaptureEnabled):
            settings.setAttribute(attribute, False)
        self.view.setPage(self.page)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)

        top = QHBoxLayout()
        self.width_buttons = []
        for label, width in WIDTHS:
            button = QPushButton(label)
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setChecked(width == 0)
            button.clicked.connect(lambda _checked=False, size=width: self._resize_page(size))
            top.addWidget(button)
            self.width_buttons.append(button)
        top.addStretch()
        self.internet = QCheckBox("Permitir internet")
        self.internet.setToolTip("Só se a página precisar de fontes, imagens ou bibliotecas da internet. "
                                 "Com ela ligada, a página pode enviar para fora o que estiver escrito nela.")
        self.internet.toggled.connect(self._set_internet)
        again, keep = QPushButton("Recarregar"), QPushButton(keep_label)
        again.clicked.connect(self.reload)
        keep.clicked.connect(self.save)
        for widget in (self.internet, again, keep):
            top.addWidget(widget)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.status.setStyleSheet("color: #fbbf24")
        self.status.hide()
        middle = QHBoxLayout()
        middle.addStretch(1)
        middle.addWidget(self.view, 1000)
        middle.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.addLayout(top)
        layout.addWidget(self.status)
        layout.addLayout(middle, 1)
        self.reload()

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt API)
        _way_out(id(self), False)
        self.page.deleteLater()      # before its profile, which goes with the window
        super().closeEvent(event)
        self.closed.emit()

    def _tell(self, text: str) -> None:
        if not self.gate.internet and "Failed to load" in text:
            text = "A página pediu algo da internet, que está desligada nesta prévia."
        self.status.setText(text)
        self.status.show()

    def _resize_page(self, width: int) -> None:
        self.view.setMaximumWidth(width or 16_777_215)

    def _set_internet(self, on: bool) -> None:
        self.gate.internet = on
        _way_out(id(self), on)
        self.reload()

    def reload(self) -> None:
        self.status.hide()
        self.page.load(self._home)

    def save(self) -> None:
        message = self._keep()
        if message:
            self._tell(message)

