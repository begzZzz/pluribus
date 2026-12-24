"""Local log for problems (1.0). No conversation, demand or memory text is ever written here."""

from __future__ import annotations

import logging
import os
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path


def logs_folder() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    return (Path(base) / "Pluribus" if base else Path.home() / ".pluribus") / "logs"


def start_logging(folder: Path | None = None) -> Path | None:
    folder = folder or logs_folder()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(folder / "pluribus.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    except OSError:
        return None     # the app works without a log
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.WARNING)

    def on_error(kind, value, trace) -> None:
        if not issubclass(kind, KeyboardInterrupt):
            root.critical("Erro não tratado", exc_info=(kind, value, trace))
        if sys.__stderr__ is not None:
            sys.__excepthook__(kind, value, trace)
    sys.excepthook = on_error
    threading.excepthook = lambda args: on_error(args.exc_type, args.exc_value, args.exc_traceback)
    return folder / "pluribus.log"
