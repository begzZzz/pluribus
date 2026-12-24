"""Connecting the user's ElevenLabs account, inside Configurações (1.0)."""

from __future__ import annotations

from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from pluribus.desktop.cloud_voice import KEYS_PAGE, MODELS

WHAT_GOES = ("Com esta voz, o texto de cada frase falada vai para o ElevenLabs e gasta os créditos da sua conta. Não vão: buscas "
             "no cérebro, a Inbox e frases com dados sensíveis, que usam uma voz deste PC. A sua fala no microfone também não vai.")


class CloudVoiceBox(QWidget):
    chosen = Signal(str, str, str)      # voice id, name, model
    disconnected = Signal()

    def __init__(self, account, voice_id: str, model: str, parent=None) -> None:
        super().__init__(parent)
        self._account, self._voice_id = account, voice_id
        self._asked = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        note = QLabel(WHAT_GOES)
        note.setObjectName("hint")
        note.setWordWrap(True)
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText("Cole aqui a chave de API do ElevenLabs")
        self.key_edit.setAccessibleName("Chave de API do ElevenLabs")
        self.key_edit.setMaxLength(300)
        self.connect_button = QPushButton("Conectar")
        self.where_button = QPushButton("Criar uma chave…")
        self.key_row = QWidget()
        row = QHBoxLayout(self.key_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.key_edit, 1)
        row.addWidget(self.connect_button)
        row.addWidget(self.where_button)
        self.voices = QComboBox()
        self.voices.setAccessibleName("Voz do ElevenLabs")
        self.models = QComboBox()
        self.models.setAccessibleName("Qualidade da voz do ElevenLabs")
        for key, label in MODELS:
            self.models.addItem(label, key)
        self.models.setCurrentIndex(max(0, self.models.findData(model)))
        self.leave_button = QPushButton("Desconectar")
        self.voice_row = QWidget()
        row = QHBoxLayout(self.voice_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.voices, 1)
        row.addWidget(self.models)
        row.addWidget(self.leave_button)
        self.status = QLabel()
        self.status.setObjectName("hint")
        self.status.setWordWrap(True)
        for widget in (note, self.key_row, self.voice_row, self.status):
            layout.addWidget(widget)
        self.connect_button.clicked.connect(self._connect)
        self.key_edit.returnPressed.connect(self._connect)
        self.where_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(KEYS_PAGE)))
        self.voices.activated.connect(lambda _index: self._choose())
        self.models.activated.connect(lambda _index: self._choose())
        self.leave_button.clicked.connect(self._leave)
        account.listed.connect(self._listed)
        self._arrange()

    def _arrange(self) -> None:
        connected = self.voices.count() > 0
        self.voice_row.setVisible(connected)
        self.key_row.setVisible(not connected)

    def start(self) -> None:
        """The user picked this voice: use the key already kept, or ask for one."""
        if self._account.key:
            self._ask()
        elif not self.status.text():
            self.status.setText("Em Criar uma chave, dê permissão a Text to Speech e Voices (leitura). A de User (leitura) é "
                                "opcional e serve para mostrar os créditos. A chave fica no cofre do Windows.")

    def showEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().showEvent(event)
        if not self._asked:                 # the list comes from the service only when the user is looking
            self.start()

    def _ask(self) -> None:
        self._asked = True
        self.status.setText("Procurando as suas vozes…")
        self._account.refresh()

    def _connect(self) -> None:
        key = self.key_edit.text()
        if key.strip():
            self._asked = True
            self.connect_button.setEnabled(False)
            self.status.setText("Conectando…")
            self._account.connect_with(key)

    def _listed(self, voices, credits, problem: str) -> None:
        self.connect_button.setEnabled(True)
        if problem:
            self.status.setText(problem)
            return
        first = self.voices.count() == 0 and self.key_edit.text() != ""
        self.key_edit.clear()               # never stays on the screen
        self.voices.clear()
        for voice_id, name, own in voices:
            self.voices.addItem(name if own else f"{name} (da ElevenLabs)", voice_id)
        self.voices.setCurrentIndex(max(0, self.voices.findData(self._voice_id)))
        self.status.setText("Conectado." if credits is None else
                            f"Conectado. Créditos do mês: {credits[0]:,} de {credits[1]:,} usados.".replace(",", "."))
        self._arrange()
        if first or not self._voice_id:
            self._choose()

    def _choose(self) -> None:
        self._voice_id = self.voices.currentData()
        name = self.voices.currentText().removesuffix(" (da ElevenLabs)")
        self.chosen.emit(self._voice_id, name, self.models.currentData())

    def _leave(self) -> None:
        gone = self._account.forget()
        self.voices.clear()
        self._voice_id, self._asked = "", False
        self.status.setText("Desconectado. A chave foi apagada deste PC." if gone else
                            "Não foi possível apagar a chave. Apague em Gerenciador de Credenciais do Windows, item Pluribus/elevenlabs.")
        self._arrange()
        self.disconnected.emit()
