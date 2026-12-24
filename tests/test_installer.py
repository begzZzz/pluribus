"""1.0: what goes in the installer. The real one is built and installed on Windows by GitHub Actions."""
import importlib.util
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "instalador" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_what_the_app_imports_from_qt_stays(tmp_path):
    slim, qt = _script("enxugar"), tmp_path / "Lib/site-packages/PySide6"
    used = set(re.findall(r"PySide6\.Qt(\w+)", "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "src").rglob("*.py"))))
    used |= {"OpenGL", "OpenGLWidgets", "WebChannel", "Positioning", "PrintSupport", "Svg", "QuickControls2", "QuickControls2Basic",
             "QuickTemplates2", "QuickShapes", "QuickLayouts"}
    gone = {"Charts", "DataVisualization", "Graphs", "GraphsWidgets", "VirtualKeyboard", "Quick3D", "Quick3DPhysics", "NetworkAuth",
            "3DCore", "Designer", "DesignerComponents", "StateMachineQml"}
    qt.mkdir(parents=True)
    for name in used | gone:
        (qt / f"Qt6{name}.dll").touch()
        (qt / f"Qt{name}.pyd").touch()
    for name in ("QtWebEngineProcess.exe", "assistant.exe", "pyside6.abi3.dll", "avcodec-63.dll", "QtCore.pyi"):
        (qt / name).touch()
    slim.main(tmp_path)
    left = {path.name for path in qt.iterdir()}
    assert not [name for name in used if f"Qt6{name}.dll" not in left or f"Qt{name}.pyd" not in left]
    assert not [name for name in gone if f"Qt6{name}.dll" in left or f"Qt{name}.pyd" in left]
    assert {"QtWebEngineProcess.exe", "pyside6.abi3.dll", "avcodec-63.dll"} <= left and "assistant.exe" not in left


def test_every_program_that_goes_has_its_license(tmp_path):
    info = tmp_path / "Lib/site-packages/coisa-1.0.dist-info"
    (info / "licenses").mkdir(parents=True)
    (info / "METADATA").write_text("Name: coisa\nVersion: 1.0\nLicense-Expression: MIT\n", encoding="utf-8")
    (info / "licenses/LICENSE").write_text("texto da licença", encoding="utf-8")
    (tmp_path / "LICENSE.txt").write_text("PSF", encoding="utf-8")
    text = _script("avisos").notices(tmp_path)
    assert "coisa 1.0 (MIT)\n\ntexto da licença" in text and "LGPL" in text and "PSF" in text


def test_the_pieces_agree():
    script, setup = ((ROOT / "instalador" / name).read_text(encoding="utf-8") for name in ("construir.ps1", "pluribus.iss"))
    from pluribus import __version__
    assert f'version = "{__version__}"' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(r"\$pyHash = '[0-9a-f]{64}'", script) and "PrivilegesRequired=lowest" in setup
    app = (ROOT / "src/pluribus/desktop/app.py").read_text(encoding="utf-8")
    assert 'SetCurrentProcessExplicitAppUserModelID("Pluribus.Desktop")' in app and 'AppUserModelID: "Pluribus.Desktop"' in setup
    assert all((ROOT / "licencas" / f"{name}.txt").is_file() for name in ("LGPL-3.0", "GPL-3.0", "APACHE-2.0"))


@pytest.mark.skipif(sys.platform == "win32", reason="o GitHub Actions roda este teste no app instalado")
def test_the_walk_through_the_app(tmp_path):
    import json
    import os
    import subprocess
    done = subprocess.run([sys.executable, "-m", "pluribus.desktop.smoke", str(tmp_path)], capture_output=True, text=True, timeout=90,
                          env={**os.environ, "PYTHONPATH": str(ROOT / "src"), "QT_QPA_PLATFORM": "offscreen"})
    assert done.returncode == 0, done.stdout + done.stderr[-2000:]
    assert all(json.loads((tmp_path / "resultado.json").read_text(encoding="utf-8"))["checks"].values())
