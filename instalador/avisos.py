"""Joins the licenses of everything that goes in the installer in one text.

    python avisos.py PASTA_DO_PYTHON ARQUIVO_DE_SAIDA
"""

from __future__ import annotations

import sys
from email import message_from_string
from pathlib import Path

QT = """Qt e PySide6 (LGPL 3.0)
O Pluribus usa o Qt e o PySide6, da The Qt Company, sob a GNU Lesser General Public License, versão 3. As bibliotecas ficam
em arquivos separados, dentro da pasta de instalação (python\\Lib\\site-packages\\PySide6), sem nenhuma mudança: você pode
trocá-las por outra versão compatível. Os textos da LGPL e da GPL estão na pasta licencas. Código-fonte:
https://download.qt.io/official_releases/QtForPython/ e https://code.qt.io. O QtWebEngine inclui partes do Chromium, cujas
licenças estão em https://doc.qt.io/qt-6/qtwebengine-licensing.html. O QtMultimedia leva bibliotecas do FFmpeg (LGPL 2.1),
https://ffmpeg.org.
"""


def _texts(info: Path) -> list[Path]:
    wanted = ("licen", "copying", "notice")
    return sorted(path for path in info.rglob("*") if path.is_file() and any(word in path.name.lower() for word in wanted))


def notices(root: Path) -> str:
    parts = ["Pluribus: programas de terceiros incluídos no instalador\n", QT]
    python = root / "LICENSE.txt"
    parts.append("Python (PSF License)\nhttps://www.python.org\n\n" + python.read_text(encoding="utf-8", errors="replace"))
    for info in sorted((root / "Lib" / "site-packages").glob("*.dist-info"), key=lambda path: path.name.lower()):
        meta = message_from_string((info / "METADATA").read_text(encoding="utf-8", errors="replace"))
        name = meta["Name"]
        if name.lower() == "pluribus" or name.lower().startswith(("pyside6", "shiboken6")):
            continue
        texts = [path.read_text(encoding="utf-8", errors="replace").strip() for path in _texts(info)]
        license_name = meta["License-Expression"] or (meta["License"] or "").splitlines()[:1]
        license_name = license_name if type(license_name) is str else "".join(license_name)
        parts.append(f"{name} {meta['Version']} ({license_name or 'ver o texto'})\n\n" + "\n\n".join(texts))
    return ("\n\n" + "=" * 100 + "\n\n").join(parts) + "\n"


if __name__ == "__main__":
    Path(sys.argv[2]).write_text(notices(Path(sys.argv[1])), encoding="utf-8")
