"""Assisted delivery (0.6c): copy the approved package, open the right app, catch the answer.

Nothing is typed, clicked or read inside the IA apps. The user pastes, sends
and copies the answer; Pluribus only uses the Windows clipboard:

- the copied package is marked so Windows keeps it out of the clipboard
  history (Win+V) and out of the cloud clipboard;
- the clipboard is read only while a package is waiting for its answer, and
  only changes that happen after the package was copied are considered.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QByteArray, QMimeData, QObject, QTimer, Signal
from PySide6.QtGui import QClipboard, QImage

from pluribus.desktop import copied_image
from pluribus.orchestration.plan import StepKind
from pluribus.orchestration.session import DemandSession, Package, Purpose

# Documented Windows clipboard formats; a DWORD 0 opts the content out.
HISTORY_FORMAT = "CanIncludeInClipboardHistory"
CLOUD_FORMAT = "CanUploadToCloudClipboard"
_DWORD_ZERO = b"\x00\x00\x00\x00"


def _windows_format(name: str) -> str:
    return f'application/x-qt-windows-mime;value="{name}"'


# Marks what Pluribus itself copied, so the answer catcher never takes it for an answer.
OWN_FORMAT = "application/x-pluribus-copy"


def _protect(mime: QMimeData) -> QMimeData:
    for name in (HISTORY_FORMAT, CLOUD_FORMAT):
        mime.setData(_windows_format(name), QByteArray(_DWORD_ZERO))
    mime.setData(OWN_FORMAT, QByteArray(b"1"))
    return mime


def protected_mime(text: str) -> QMimeData:
    mime = QMimeData()
    mime.setText(text)
    return _protect(mime)


def copy_protected(clipboard: QClipboard, text: str) -> None:
    clipboard.setMimeData(protected_mime(text), QClipboard.Mode.Clipboard)


def copy_protected_image(clipboard: QClipboard, image: QImage) -> None:
    mime = QMimeData()
    mime.setImageData(image)
    clipboard.setMimeData(_protect(mime), QClipboard.Mode.Clipboard)


def copy_protected_png(clipboard: QClipboard, png: bytes) -> bool:
    image = QImage.fromData(png, "PNG")
    if image.isNull():
        return False
    copy_protected_image(clipboard, image)
    return True


def instruction(package: Package, ia_name: str, step_kind: StepKind | None = None) -> str:
    """What the user does in the official app. Pluribus never says 'sent': the user sends."""
    where = f"na conversa com {ia_name}"
    if package.purpose is Purpose.PLAN:
        where = f"na conversa com {ia_name} (CEO)"
    if step_kind is StepKind.IMAGE:
        back = "Quando a imagem ficar pronta, baixe: o Pluribus pega sozinho na pasta Downloads. Copiar a imagem (botão direito > Copiar imagem) também serve."
    elif package.purpose is Purpose.STEP:
        back = ("Quando a resposta chegar, use o botão de copiar do bloco de código da resposta. "
                "Se a resposta for uma imagem, copie a imagem (botão direito > Copiar imagem).")
    elif package.purpose is Purpose.REVISION:
        back = "Quando a resposta chegar, use o botão de copiar do bloco de código da resposta."
    else:
        back = "Quando a resposta chegar, use o botão de copiar da própria resposta."
    if package.images:
        count = len(package.images)
        attach = "a imagem" if count == 1 else f"as {count} imagens"
        return (f"Pedido copiado. Cole com Ctrl+V {where}. Antes de enviar, use \"Copiar imagem\" aqui no "
                f"Pluribus e cole {attach} na mesma mensagem. Depois envie. {back} "
                "O Pluribus recebe a cópia sozinho.")
    return f"Pedido copiado. Cole com Ctrl+V {where} e envie. {back} O Pluribus recebe a cópia sozinho."


@dataclass(frozen=True)
class CapturedAnswer:
    package_id: str
    text: str
    image_png: bytes | None = None


class ResponseCatcher(QObject):
    """Listens to the clipboard only while armed; the first new answer disarms it."""

    captured = Signal(object)  # CapturedAnswer
    ignored = Signal(str)      # a copy that was not taken, and why (e.g. text where an image is expected)

    def __init__(self, clipboard: QClipboard, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._clipboard = clipboard
        self._package_id: str | None = None
        self._sent_text = ""
        self._accept_image = False
        self._require_image = False
        self._retrying = False
        self._connected = False

    @property
    def armed(self) -> bool:
        return self._package_id is not None

    @property
    def package_id(self) -> str | None:
        return self._package_id

    def arm(self, package_id: str, sent_text: str, accept_image: bool = False, require_image: bool = False) -> None:
        self._package_id = package_id
        self._sent_text = sent_text.strip()
        self._accept_image = accept_image or require_image
        self._require_image = require_image
        if not self._connected:
            self._clipboard.dataChanged.connect(self._on_changed)
            self._connected = True

    def cancel(self) -> None:
        self._package_id = None
        self._sent_text = ""
        if self._connected:
            self._clipboard.dataChanged.disconnect(self._on_changed)
            self._connected = False

    def _retry(self) -> None:
        try:
            if self._package_id is not None and self._require_image \
                    and copied_image.read(self._clipboard.mimeData(QClipboard.Mode.Clipboard)) is not None:
                self._on_changed()
        finally:
            self._retrying = False

    def _on_changed(self) -> None:
        if self._package_id is None:
            return  # never read the clipboard while not waiting for an answer
        mime = self._clipboard.mimeData(QClipboard.Mode.Clipboard)
        if mime is None or mime.hasFormat(OWN_FORMAT):
            return  # something Pluribus itself copied (the request or an attached image)
        # An image step reads every way of copying one; in a text answer only a real picture counts, not the
        # little images of the page around the text.
        image_png = copied_image.read(mime) if self._require_image or self._accept_image and mime.hasImage() else None
        text = mime.text().strip() if mime.hasText() else ""
        if image_png is None and (not text or text == self._sent_text):
            return  # our own copy, or nothing usable
        if image_png is None and self._require_image:
            # An image step stays open until the figure arrives; text alone does not close it.
            if not self._retrying:       # some apps announce the copy before the image is there
                self._retrying = True
                QTimer.singleShot(700, self, self._retry)
            self.ignored.emit("O app copiou só o endereço da imagem. Clique em \"Usar a imagem que copiei\" para o Pluribus "
                              "buscá-la." if copied_image.address(mime) else
                              "Esta etapa espera a imagem, e o que foi copiado não é uma. Copie a imagem (botão direito > "
                              "Copiar imagem) ou baixe e escolha o arquivo. Se a IA não gerou imagem, cole o texto abaixo.")
            return
        answer = CapturedAnswer(self._package_id, "" if text == self._sent_text else text, image_png)
        self.cancel()
        self.captured.emit(answer)


def submit_answer(session: DemandSession, answer: CapturedAnswer):
    """Route a captured answer to the right step of the session."""
    package = session.package(answer.package_id)
    if package.purpose is Purpose.PLAN:
        return session.submit_plan(package.package_id, answer.text)
    if package.purpose is Purpose.STEP:
        return session.submit_step(package.package_id, answer.text, answer.image_png)
    if package.purpose is Purpose.REVIEW:
        return session.submit_review(package.package_id, answer.text)
    return session.submit_revision(package.package_id, answer.text)


class AssistedDelivery(QObject):
    """Copy, open and wait: one package at a time."""

    answered = Signal(object, object)  # (CapturedAnswer, result of the session call)
    failed = Signal(str, str)          # (package_id, message)

    def __init__(self, session: DemandSession, clipboard: QClipboard,
                 open_app: Callable[[str], tuple[bool, str]], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.session = session
        self._clipboard = clipboard
        self._open_app = open_app
        self.catcher = ResponseCatcher(clipboard, self)
        self.catcher.captured.connect(self._on_captured)

    def deliver(self, package_id: str) -> str:
        """The package must already be approved by the user; returns the instruction to show."""
        package = self.session.package(package_id)
        text = self.session.release(package_id)  # refuses anything not approved
        copy_protected(self._clipboard, text)
        kind = self.arm(package)
        opened, message = self._open_app(package.platform_id)
        ia_name = self.session.team.get(package.platform_id, package.platform_id)
        lines = [instruction(package, ia_name, kind)]
        if not opened:
            lines.append(f"{message} Abra {ia_name} manualmente.")
        elif message != "App oficial aberto.":
            lines.append(message)
        return " ".join(lines)

    def arm(self, package: Package) -> StepKind | None:
        """Wait for this package's answer. Any step may answer with an image (the CEO does not always
        mark the step as "imagem"); an image step waits for the image itself."""
        kind = self.session.plan.step(package.step_id).kind if package.step_id and self.session.plan else None
        self.catcher.arm(package.package_id, package.text, accept_image=package.purpose is Purpose.STEP,
                         require_image=kind is StepKind.IMAGE)
        return kind

    def copy_attached_image(self, package_id: str, step_id: str) -> bool:
        """While a released package waits, copy one of its attached images (the catcher stays armed)."""
        package = self.session.package(package_id)
        if not package.released or package.answered or step_id not in package.images:
            return False
        return copy_protected_png(self._clipboard, self.session.image(step_id))

    def cancel(self) -> None:
        self.catcher.cancel()

    def _on_captured(self, answer: CapturedAnswer) -> None:
        try:
            result = submit_answer(self.session, answer)
        except (ValueError, RuntimeError) as error:
            self.failed.emit(answer.package_id, str(error))
            return
        self.answered.emit(answer, result)


def clipboard_protection_flags() -> dict[str, int | None] | None:
    """Read the opt-out flags from the real Windows clipboard (diagnosis and verification)."""
    try:
        import ctypes
        from ctypes import wintypes
    except ImportError:
        return None
    if not hasattr(ctypes, "windll"):
        return None
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.RegisterClipboardFormatW.restype = wintypes.UINT
    user32.GetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    if not user32.OpenClipboard(None):
        return None
    try:
        flags: dict[str, int | None] = {}
        for name in (HISTORY_FORMAT, CLOUD_FORMAT):
            handle = user32.GetClipboardData(user32.RegisterClipboardFormatW(name))
            pointer = kernel32.GlobalLock(handle) if handle else None
            if not pointer:
                flags[name] = None
                continue
            try:
                flags[name] = ctypes.c_uint32.from_address(pointer).value
            finally:
                kernel32.GlobalUnlock(handle)
        return flags
    finally:
        user32.CloseClipboard()
