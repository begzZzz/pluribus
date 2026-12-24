"""Opens the installed Pluribus as a new user would, walks through it and closes (used when the installer is built).

    python -m pluribus.desktop.smoke PASTA_PARA_O_RESULTADO

Everything of the user is in a temporary folder: no account, no key, no brain, and no IA is asked anything.
Exit code 0 means that every check passed; the folder gets a report and one picture of each screen.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path


def _terminal_answers() -> bool:
    """A real pseudo-console, as in the terminals of "Integrar IAs"."""
    from pluribus.desktop.terminals import default_spawn
    console, text, limit = default_spawn("cmd.exe /c echo terminal-ok", str(Path.home()), 80, 24), "", time.time() + 20
    while time.time() < limit and "terminal-ok" not in text:
        try:
            text += console.read(1024)
        except EOFError:
            break
    return "terminal-ok" in text


def run(folder: Path) -> dict[str, bool]:
    folder.mkdir(parents=True, exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix="pluribus-teste-"))
    os.environ.update(APPDATA=str(home / "roaming"), LOCALAPPDATA=str(home / "local"))

    from PySide6.QtCore import QEventLoop, QtMsgType, QTimer, qInstallMessageHandler
    from PySide6.QtWidgets import QApplication
    from pluribus.desktop import app as desktop
    from pluribus.desktop.ai_service import AiService
    from pluribus.desktop.voice import Voice
    from pluribus.memory.starter import create_brain
    from pluribus.settings import SettingsStore

    messages: list[str] = []

    def heard(kind, _context, text) -> None:
        if kind in (QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg) or ".qml" in text:
            messages.append(text)
    qInstallMessageHandler(heard)
    terminals = desktop.prepare_terminals()
    application = QApplication([])
    desktop.set_app_icon(application)

    def wait(milliseconds: int) -> None:
        loop = QEventLoop()
        QTimer.singleShot(milliseconds, loop.quit)
        loop.exec()

    def picture(window, name: str) -> None:
        window.grab().save(str(folder / f"{name}.png"))
    began = time.perf_counter()
    store = SettingsStore()
    window = desktop.MainWindow(settings_store=store, terminals_available=terminals, ai=AiService(which=lambda _name: None),
                                voice=Voice(), data_folder=store.path.parent)
    window.show()
    wait(1500)
    opened = time.perf_counter() - began
    checks = {"tela inicial": window.home_is_qml and not window.home_load_errors,
              "pergunta do cérebro": window.home_bridge.view.first_run}
    picture(window, "1-primeira-abertura")
    (home / "Documentos").mkdir(parents=True)
    root = create_brain(home / "Documentos", desktop.date.today())
    window._use_brain(root)
    window.reading_box.buttons()[0].click()
    wait(500)
    checks["cérebro criado"] = window.memory.status().recognized and store.path.is_file()
    checks["tela Ligue as suas IAs"] = window.first_steps.state["open"]
    picture(window, "2-ligar-as-ias")
    window.first_steps.hide()
    for number, page in enumerate(window.page_widgets, start=3):
        window.show_page(page)
        wait(700)
        picture(window, f"{number}-{page}")
    checks["demandas e canvas"] = not window.flow_load_errors and not window.canvas_load_errors
    checks["manual"] = desktop.MANUAL.is_file()
    from PySide6 import QtMultimedia, QtPdf, QtTextToSpeech     # noqa: F401 - they must be in the installer
    checks["voz e documentos"] = True
    import mcp      # noqa: F401
    if sys.platform == "win32":
        checks["terminais"] = terminals and _terminal_answers()
        checks["cofre do Windows"] = _vault_works()
    window.close()
    wait(200)
    checks["sem erros nas telas"] = not messages
    (folder / "resultado.json").write_text(json.dumps(
        {"checks": checks, "opened_in_seconds": round(opened, 1), "messages": messages[:40]}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    return checks


def _vault_works() -> bool:
    from pluribus.desktop.secret_store import default_secrets
    vault, name = default_secrets(), "teste-do-instalador"
    try:
        return vault.set(name, "valor") and vault.get(name) == "valor"
    finally:
        vault.forget(name)


if __name__ == "__main__":
    result = run(Path(sys.argv[1]))
    for check, passed in result.items():
        print("ok   " if passed else "FALHA", check)
    sys.stdout.flush()
    os._exit(0 if all(result.values()) else 1)      # the web engine takes long to leave by itself
