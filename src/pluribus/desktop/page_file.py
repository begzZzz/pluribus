"""Save a page made by a demand as one .html file (1.0). Does not need the web engine."""

from __future__ import annotations

import logging
from pathlib import Path

log = logging.getLogger(__name__)


def save_page(path: str, page: str) -> str:
    try:
        Path(path).write_text(page, encoding="utf-8", newline="\n")
    except OSError as error:
        log.warning("Página não salva (%s)", type(error).__name__)
        return "Não foi possível salvar a página nesse lugar."
    return f"Página salva em {path}. Abra o arquivo com dois cliques para ver no navegador."
