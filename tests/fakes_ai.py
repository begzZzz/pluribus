"""Fake command-line IAs for the 1.0 tests: no program runs and nothing leaves the PC."""
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication

from pluribus.desktop.ai_service import AiService


def app():
    return QApplication.instance() or QApplication([])


def pump(times=60):
    for _ in range(times):
        app().processEvents()


class FakeAi:
    """`answer(command, prompt)` returns the text, or raises RuntimeError(problem)."""

    def __init__(self, answer, installed=("claude", "codex", "agy")):
        app()
        self.answer, self.asked, self.stopped, self.hold = answer, [], 0, False
        self.runners, self.turns = [], []
        self.usage = {}             # command -> (read, reused, written); nothing = it does not say
        outer = self

        class Turn(QObject):
            done = Signal(str, str)
            piece = Signal(str)
            drawn = Signal(bytes)
            used = Signal(int, int, int)

            def __init__(self, runner, program, prompt, parent=None):
                super().__init__(parent)
                outer.runners.append(runner)
                outer.turns.append(self)
                self.command, self.prompt, self.alive = runner.command, prompt, True

            def start(self):
                outer.asked.append((self.command, self.prompt))
                if not outer.hold:
                    QTimer.singleShot(0, self.finish)

            def finish(self):
                if not self.alive:
                    return
                try:
                    text, problem = outer.answer(self.command, self.prompt), ""
                except RuntimeError as error:
                    text, problem = "", str(error)
                if self.command in outer.usage:
                    self.used.emit(*outer.usage[self.command])
                if isinstance(text, bytes):              # an image
                    self.drawn.emit(text)
                    text = "pronto"
                self.done.emit(text, problem)

            def stop(self):
                self.alive = False
                outer.stopped += 1
        self.installed = set(installed)
        self.service = AiService(which=lambda name: f"/bin/{name}" if name in self.installed else None, make_turn=Turn)


def plan(steps, reviewers, final=None):
    return "```json\n" + json.dumps({
        "pluribus_plano": 1, "resumo": "Plano", "revisores": reviewers, "etapa_final": final or steps[-1][0],
        "etapas": [{"id": i, "ia": ia, "tipo": "producao", "tarefa": task, "arquivos": files, "usa": uses}
                   for i, ia, task, files, uses in steps]}) + "\n```"


def delivery(text):
    return "```json\n" + json.dumps({"entrega": text, "observacoes": ""}) + "\n```"


APPROVE = '```json\n{"voto": "aprovar", "criticas": [], "sugestoes": []}\n```'
ADJUST = '```json\n{"voto": "ajustar", "criticas": ["curto"], "sugestoes": ["ampliar"]}\n```'
