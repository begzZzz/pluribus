"""Everything Pluribus connects to, tested at once and in plain words (1.0).

Runs only when the user clicks: each IA gets one tiny real question, the only honest proof that it is
signed in. The report has no private content, so it can be copied and sent to whoever is helping.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QCheckBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from pluribus.desktop.cloud_voice import CloudError
from pluribus.orchestration.brain import AreaLevel

MANUAL = Path(__file__).parent / "manual" / "manual.html"
INSTALL = {
    "claude": ("Claude Code", "irm https://claude.ai/install.ps1 | iex", "claude"),
    "chatgpt": ("Codex CLI", 'powershell -ExecutionPolicy ByPass -c "irm https://chatgpt.com/codex/install.ps1 | iex"', "codex"),
    "gemini": ("Antigravity CLI", "irm https://antigravity.google/cli/install.ps1 | iex", "agy"),
}
OK, WARN, FAIL, WAIT, INFO = "ok", "aviso", "falha", "testando", "info"
_MARKS = {OK: ("●", "#7de6ba", "Funcionando"), WARN: ("●", "#ffca78", "Atenção"), FAIL: ("●", "#ff8194", "Não funciona"),
          WAIT: ("○", "#c09cff", "Testando…"), INFO: ("○", "#c7bad8", "Opcional")}
IMAGE_TEST = "Um círculo verde simples num fundo branco."


@dataclass(frozen=True)
class Result:
    name: str
    state: str
    text: str
    fix: str = ""


class ConnectionCheck(QObject):
    changed = Signal()
    finished = Signal()
    _voice_told = Signal(int, str, str, str)

    def __init__(self, ai, names: Callable[[], dict], memory: Callable, levels: Callable, account, voice=None,
                 terminals: Callable[[], bool] = lambda: False, parent=None) -> None:
        super().__init__(parent)
        self._ai, self._names, self._memory, self._levels = ai, names, memory, levels
        self._account, self._voice, self._terminals = account, voice, terminals
        self.results: dict[str, Result] = {}
        self._turn = 0
        self._requests: list = []
        self._voice_told.connect(self._on_voice)

    @property
    def running(self) -> bool:
        return any(result.state == WAIT for result in self.results.values())

    def _put(self, key: str, name: str, state: str, text: str, fix: str = "") -> None:
        self.results[key] = Result(name, state, text, fix)

    def start(self, with_image: bool = False) -> None:
        if self.running:
            return
        self._turn += 1
        self.results, self._requests = {}, []
        self._ai.refresh()
        for platform_id in INSTALL:
            self._check_ia(platform_id)
        self._check_image(with_image)
        self._put("muse", "Muse (Meta)", INFO, "Participa pelo app dele: você leva o pedido e traz a resposta.")
        self._check_brain()
        self._check_voice()
        self._put("terminais", "Terminais", *((OK, "Prontos no Integrar IAs.") if self._terminals() else
                  (WARN, "Não abriram nesta sessão.", "Feche e abra o Pluribus. Se continuar, reinstale.")))
        self.changed.emit()
        if not self.running:
            self.finished.emit()

    def _settle(self, turn: int, key: str, *result) -> None:
        if turn != self._turn:
            return
        self._put(key, *result)
        self.changed.emit()
        if not self.running:
            self._requests = []
            self.finished.emit()

    # ----- the IAs -----
    def _check_ia(self, platform_id: str) -> None:
        name, (program, command, run) = self._names()[platform_id], INSTALL[platform_id]
        request = self._ai.ask(platform_id, "Responda apenas com a palavra: pronto")
        if request is None:
            self._put(platform_id, name, INFO, f"O {program} não está neste PC. Sem ele, {name} só participa copiando e colando.",
                      f"clique em Ligar as IAs…, acima. À mão: no PowerShell, rode\n     {command}\n     Depois rode {run}, entre com a sua conta e teste de novo.")
            return
        turn, began = self._turn, time.monotonic()
        self._put(platform_id, name, WAIT, "Perguntando…")

        def done(_answer: str, problem: str) -> None:
            if problem:
                self._settle(turn, platform_id, name, FAIL, problem,
                             f"Abra o PowerShell, rode {run} e confira se a sua conta entra e se o plano inclui o {program}.")
            else:
                self._settle(turn, platform_id, name, OK, f"Respondeu em {time.monotonic() - began:.0f} s.")
        request.done.connect(done)
        self._requests.append(request)

    def _check_image(self, wanted: bool) -> None:
        ready = self._ai.drawers()
        if not ready:
            self._put("imagem", "Imagens", INFO, "Precisa do Codex (ChatGPT) ou do Agy (Gemini). Sem eles, as imagens são geradas "
                                                 "por você, no app da IA.")
        for platform_id in ready:
            self._check_drawer(platform_id, "imagem" if platform_id == "chatgpt" else f"imagem-{platform_id}", wanted)

    def _check_drawer(self, platform_id: str, key: str, wanted: bool) -> None:
        name = f"Imagens ({self._names()[platform_id]})"
        if not wanted:
            self._put(key, name, INFO, "Não testado. Marque Gerar uma imagem também e teste de novo.")
            return
        turn, got = self._turn, []
        request = self._ai.draw(platform_id, IMAGE_TEST)
        if request is None:
            self._put(key, name, FAIL, "O programa não abriu.")
            return
        self._put(key, name, WAIT, "Gerando uma imagem. Leva 1 ou 2 minutos…")
        request.drawn.connect(lambda png: got.append(len(png)))
        request.done.connect(lambda _answer, problem: self._settle(turn, key, name, *(
            (OK, "Gerou uma imagem de teste.") if got and not problem else
            (FAIL, problem or "Não veio nenhuma imagem.", "Pede um plano pago do ChatGPT e o login dele no Codex." if platform_id == "chatgpt" else
             "Confira o limite do seu plano do Google e o login no agy."))))
        self._requests.append(request)

    # ----- the rest -----
    def _check_brain(self) -> None:
        memory = self._memory()
        if not memory.configured or not memory.status().root_exists:
            self._put("cerebro", "Cérebro", WARN, "Nenhuma pasta escolhida.", "No Início, clique em Criar pasta Cérebro ou escolha a sua.")
            return
        count = len(memory.documents())
        shared = sum(1 for level in self._levels().values() if level is not AreaLevel.LOCAL_ONLY)
        if not shared:
            self._put("cerebro", "Cérebro", WARN, f"{count} documentos, mas nenhuma área liberada: as IAs não veem nada.",
                      "Abaixo, em O que as IAs podem ler do seu cérebro, libere a leitura.")
        else:
            self._put("cerebro", "Cérebro", OK, f"{count} documentos, {shared} {'área liberada' if shared == 1 else 'áreas liberadas'}.")

    def _check_voice(self) -> None:
        if self._voice is None:
            return
        from PySide6.QtMultimedia import QMediaDevices
        if QMediaDevices.defaultAudioInput().isNull():
            self._put("microfone", "Microfone", WARN, "Nenhum microfone foi encontrado.", "Conecte um e teste de novo.")
        elif self._voice.ear.installed() and self._voice.ear.downloaded():
            self._put("microfone", "Microfone", OK, "Pronto para ouvir você.")
        else:
            self._put("microfone", "Microfone", INFO, "O componente que entende a fala ainda não foi instalado.",
                      "No Início, clique no microfone e aceite a instalação. É uma vez só.")
        if not self._account.key:
            self._put("elevenlabs", "Voz do ElevenLabs", INFO, "Não conectada. As outras vozes funcionam sem ela.")
            return
        self._put("elevenlabs", "Voz do ElevenLabs", WAIT, "Conferindo a conta…")
        turn = self._turn

        def work() -> None:
            try:
                client = self._account.client()
                voices, credits = client.voices(), client.credits()
            except CloudError as error:
                self._voice_told.emit(turn, FAIL, f"Não respondeu: {error}.", "Em Voz do assistente, desconecte e conecte de novo.")
                return
            left = f" Restam {credits[1] - credits[0]:,} créditos no mês.".replace(",", ".") if credits else ""
            self._voice_told.emit(turn, OK, f"Conta conectada, com {len(voices)} {'voz' if len(voices) == 1 else 'vozes'}.{left}", "")
        threading.Thread(target=work, name="pluribus-conexoes", daemon=True).start()

    def _on_voice(self, turn: int, state: str, text: str, fix: str) -> None:
        self._settle(turn, "elevenlabs", "Voz do ElevenLabs", state, text, fix)

    def report(self) -> str:
        lines = ["Teste de conexões do Pluribus"]
        for result in self.results.values():
            lines.append(f"- {result.name}: {_MARKS[result.state][2]}. {result.text}")
        return "\n".join(lines)


class ConnectionsBox(QWidget):
    """The section in Configurações."""

    def __init__(self, check: ConnectionCheck, parent=None) -> None:
        super().__init__(parent)
        self.check = check
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.test_button = QPushButton("Testar todas as conexões")
        self.image_check = QCheckBox("Gerar uma imagem também (gasta mais)")
        self.copy_button = QPushButton("Copiar resultado")
        self.manual_button = QPushButton("Abrir o manual")
        self.connect_button = QPushButton("Ligar as IAs…")
        for widget in (self.test_button, self.image_check):
            row.addWidget(widget)
        row.addStretch()
        for widget in (self.copy_button, self.connect_button, self.manual_button):
            row.addWidget(widget)
        note = QLabel("Faz uma pergunta mínima a cada IA, o que gasta um pouco dos seus planos. Só roda quando você clica.")
        note.setObjectName("hint")
        note.setWordWrap(True)
        layout.addLayout(row)
        layout.addWidget(note)
        self._rows = QVBoxLayout()
        self._rows.setSpacing(6)
        layout.addLayout(self._rows)
        self.labels: dict[str, QLabel] = {}
        self.test_button.clicked.connect(lambda: check.start(self.image_check.isChecked()))
        self.copy_button.clicked.connect(lambda: QApplication.clipboard().setText(check.report()))
        check.changed.connect(self._show)
        self._show()

    def _show(self) -> None:
        results = self.check.results
        for key in [key for key in self.labels if key not in results]:
            self.labels.pop(key).deleteLater()
        for key, result in results.items():
            label = self.labels.get(key)
            if label is None:
                label = self.labels[key] = QLabel()
                label.setWordWrap(True)
                label.setTextFormat(label.textFormat().PlainText)
                label.setTextInteractionFlags(label.textInteractionFlags().TextSelectableByMouse)
                self._rows.addWidget(label)
            mark, color, said = _MARKS[result.state]
            fix = f"\n     Como resolver: {result.fix}" if result.fix else ""
            label.setText(f"{mark}  {result.name} · {said}\n     {result.text}{fix}")
            label.setStyleSheet(f"color: {color};")
        self.test_button.setEnabled(not self.check.running)
        self.test_button.setText("Testando…" if self.check.running else "Testar todas as conexões")
        self.copy_button.setVisible(bool(results) and not self.check.running)
