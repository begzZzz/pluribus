"""A message over any page (1.0), with one action. Used by "Salvar no cérebro" and its undo."""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget


class Toast(QFrame):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("toast")
        self.setStyleSheet("#toast { background: #2a1c4a; border: 1px solid #c084fc; border-radius: 14px; }"
                           "#toast QLabel { background: transparent; color: #f3edfc; font-size: 14px; }"
                           "#toast QPushButton { background: #5b21b6; color: #f3edfc; border: 1px solid #6d3fd0;"
                           " border-radius: 9px; padding: 6px 14px; }")
        row = QHBoxLayout(self)
        row.setContentsMargins(18, 12, 12, 12)
        row.setSpacing(12)
        self.label = QLabel()
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setWordWrap(True)
        self.action = QPushButton()
        self.close_button = QPushButton("Fechar")
        self.close_button.clicked.connect(self.hide)
        self.action.clicked.connect(self._act)
        row.addWidget(self.label, 1)
        row.addWidget(self.action)
        row.addWidget(self.close_button)
        self._callback: Callable[[], None] | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)
        parent.installEventFilter(self)
        self.hide()

    def show_message(self, text: str, action: str = "", callback: Callable[[], None] | None = None,
                     seconds: int = 12) -> None:
        self.label.setText(text)
        self._callback = callback
        self.action.setText(action)
        self.action.setVisible(bool(action))
        self._place()
        self.show()
        self.raise_()
        self._timer.start(seconds * 1000)

    def _act(self) -> None:
        callback, self._callback = self._callback, None
        self.hide()
        if callback is not None:
            callback()

    def _place(self) -> None:
        width = min(680, self.parentWidget().width() - 60)
        self.setFixedWidth(width)
        self.adjustSize()
        self.move((self.parentWidget().width() - width) // 2, self.parentWidget().height() - self.height() - 112)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 (Qt API)
        if event.type() == QEvent.Type.Resize and self.isVisible():
            self._place()
        return False
