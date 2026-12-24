"""Takes out of the installed Python what Pluribus does not use.

Two reasons: the size, and the license. Some Qt modules are offered only under the GPL or a commercial
license (Charts, Data Visualization, Graphs, Virtual Keyboard, Quick 3D Physics...): they are not distributed.

    python enxugar.py PASTA_DO_PYTHON
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

QT_OUT = ("3D", "Quick3D", "Charts", "DataVisualization", "Graphs", "VirtualKeyboard", "NetworkAuth", "HttpServer", "Designer",
          "Help", "Location", "Bluetooth", "Nfc", "Sensors", "SerialBus", "SerialPort", "Scxml", "StateMachine", "RemoteObjects",
          "SpatialAudio", "WebView", "CanvasPainter", "LabsStyleKit", "UiTools", "Test", "QuickTest", "Sql", "AxContainer",
          "QuickControls2Material", "QuickControls2Imagine", "QuickControls2Universal", "QuickControls2Fusion",
          "QuickControls2FluentWinUI3", "QmlCompiler", "QmlLS", "Lottie", "QuickTimeline", "QuickVectorImage", "Protobuf", "Grpc",
          "Coap", "Mqtt", "OpcUa", "InterfaceFramework", "InsightTracker", "QmlLocalStorage", "QuickEffectMaker", "TaskTree")
FOLDERS = ("include", "typesystems", "metatypes", "glue", "doc", "scripts", "support", "examples", "lib", "modules")
QML_OUT = ("Qt3D", "Qt5Compat", "QtCharts", "QtDataVisualization", "QtGraphs", "QtGraphs2D", "QtLocation", "QtQuick3D",
           "QtRemoteObjects", "QtScxml", "QtSensors", "QtTest", "QtWebView", "QtTextToSpeech", "QtQml/StateMachine", "QtQuick/VirtualKeyboard",
           "QtQuick/Controls/Material", "QtQuick/Controls/Imagine", "QtQuick/Controls/Universal", "QtQuick/Controls/Fusion",
           "QtQuick/Controls/FluentWinUI3", "QtQuick/Controls/designer", "QtQuick/Pdf", "QtQuick/Scene2D", "QtQuick/Scene3D",
           "QtQuick/Timeline", "QtQuick/VectorImage", "QtQuick/Particles", "QtQuick/LocalStorage", "Qt/labs/StyleKit",
           "Qt/labs/lottieqt", "Qt/labs/assetdownloader")
PLUGINS_OUT = ("assetimporters", "canbus", "designer", "geometryloaders", "geoservices", "platforminputcontexts", "position",
               "qmltooling", "renderers", "renderplugins", "sceneparsers", "scxmldatamodel", "sensors", "sqldrivers",
               "webview", "vectorimageformats")
LANGUAGES = ("pt", "pt_BR", "en")
PYTHON_OUT = ("include", "libs", "tcl", "Lib/test", "Lib/idlelib", "Lib/tkinter", "Lib/turtledemo", "Lib/turtle.py", "Lib/ensurepip")


def _drop(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def _out(name: str) -> bool:
    """Is this Qt library or module one of those that do not go? "Quick3DUtils" goes with "Quick3D"; "Quick" stays."""
    return any(name == out or (name.startswith(out) and out in ("3D", "Quick3D", "Charts", "DataVisualization", "Graphs", "Designer",
               "VirtualKeyboard", "QmlLS", "Lottie", "LabsStyleKit", "QuickTimeline", "QuickVectorImage", "QuickTest", "Sensors",
               "Scxml", "StateMachine", "RemoteObjects", "SpatialAudio", "WebView", "Protobuf", "Grpc", "Location", "CanvasPainter",
               "QuickControls2Material", "QuickControls2Imagine", "QuickControls2Universal", "QuickControls2Fusion",
               "QuickControls2FluentWinUI3")) for out in QT_OUT)


def slim_qt(qt: Path) -> None:
    for name in FOLDERS:
        _drop(qt / name)
    for name in QML_OUT:
        _drop(qt / "qml" / name)
    for name in PLUGINS_OUT:
        _drop(qt / "plugins" / name)
    for path in list(qt.iterdir()):
        name = path.name
        if path.suffix in (".pyi", ".lib", ".qmltypes") or (path.suffix == ".exe" and name != "QtWebEngineProcess.exe"):
            _drop(path)
        elif (name.startswith("Qt6") and path.suffix == ".dll" and _out(path.stem[3:])) or \
                (name.startswith("Qt") and path.suffix == ".pyd" and _out(path.stem.split(".")[0][2:])):
            _drop(path)
    for path in (qt / "resources").glob("*"):
        if "devtools" in path.name or ".debug." in path.name:
            _drop(path)
    translations = qt / "translations"
    for path in translations.glob("*.qm"):
        if path.stem.split("_", 1)[-1] not in LANGUAGES:
            _drop(path)
    for path in (translations / "qtwebengine_locales").glob("*.pak"):
        if path.stem not in ("pt-BR", "en-US"):
            _drop(path)


def main(root: Path) -> None:
    for name in PYTHON_OUT:
        _drop(root / name)
    for pattern in ("tcl*.dll", "tk*.dll", "_tkinter.pyd", "_test*.pyd"):
        for path in (root / "DLLs").glob(pattern):
            _drop(path)
    slim_qt(root / "Lib" / "site-packages" / "PySide6")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
