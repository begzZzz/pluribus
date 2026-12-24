"""Bridge between the Qt-free HomeViewModel and the QML home screen."""

from __future__ import annotations

from dataclasses import fields, is_dataclass
from pathlib import Path
from typing import Callable

from PySide6.QtCore import Property, QObject, QUrl, Signal, Slot

from pluribus.desktop.viewmodels import HomeViewModel, build_home_view_model

QML_DIR = Path(__file__).with_name("qml")
MAIN_QML = QML_DIR / "Main.qml"


def to_qml(value):
    """Dataclasses -> dicts, tuples -> lists: plain values QML can read."""
    if is_dataclass(value):
        return {item.name: to_qml(getattr(value, item.name)) for item in fields(value)}
    if isinstance(value, (tuple, list)):
        return [to_qml(item) for item in value]
    return value


class HomeBridge(QObject):
    """Exposes the home ViewModel to QML and forwards user intents to the window.

    The bridge holds no state of its own beyond the last ViewModel. It never
    reads window titles, conversation content or credentials.
    """

    modelChanged = Signal()
    motionChanged = Signal()
    demandChanged = Signal()
    navigationRequested = Signal(str)
    memoryChoiceRequested = Signal()
    newBrainRequested = Signal()
    foundBrainAccepted = Signal()
    documentRequested = Signal(str)
    reviewed = Signal(str)

    def __init__(self, build: Callable[[], HomeViewModel], parent: QObject | None = None,
                 reduce_motion: bool = False) -> None:
        super().__init__(parent)
        self._build = build
        self._view: HomeViewModel | None = None
        self._model: dict = {}
        self._reduce_motion = bool(reduce_motion)
        # Animations run only while the home is on screen; hidden or minimized = still.
        self._active = False
        self._demand: dict = {"active": False, "roles": {}}
        self._assistant: QObject | None = None
        self._day: QObject | None = None
        self._steps: QObject | None = None
        self._found = ""
        self.reload()

    assistantChanged = Signal()

    def set_assistant(self, assistant: QObject | None) -> None:
        self._assistant = assistant
        self.assistantChanged.emit()

    stepsChanged = Signal()

    def set_first_steps(self, steps: QObject | None, found: str = "") -> None:
        """`found`: the name of a brain that is already in Documents, for who opens Pluribus for the first time."""
        self._steps, self._found = steps, found
        self.stepsChanged.emit()

    steps = Property(QObject, lambda self: self._steps, notify=stepsChanged)
    foundBrain = Property(str, lambda self: self._found, notify=stepsChanged)
    dayChanged = Signal()

    def set_day(self, day: QObject | None) -> None:
        self._day = day
        self.dayChanged.emit()

    day = Property(QObject, lambda self: self._day, notify=dayChanged)
    assistant = Property(QObject, lambda self: self._assistant, notify=assistantChanged)

    def _get_demand(self) -> dict:
        return self._demand

    def set_demand(self, summary: dict) -> None:
        """The demand in progress (from the Demandas screen) and each IA's role in it."""
        self._demand = dict(summary)
        self.demandChanged.emit()

    demand = Property("QVariantMap", _get_demand, notify=demandChanged)

    def _get_reduce_motion(self) -> bool:
        return self._reduce_motion

    def set_reduce_motion(self, value: bool) -> None:
        if bool(value) != self._reduce_motion:
            self._reduce_motion = bool(value)
            self.motionChanged.emit()

    def _get_active(self) -> bool:
        return self._active

    def set_active(self, value: bool) -> None:
        if bool(value) != self._active:
            self._active = bool(value)
            self.motionChanged.emit()

    reduceMotion = Property(bool, _get_reduce_motion, notify=motionChanged)
    active = Property(bool, _get_active, notify=motionChanged)

    @property
    def animating(self) -> bool:
        return self._active and not self._reduce_motion

    @property
    def view(self) -> HomeViewModel | None:
        return self._view

    def reload(self) -> None:
        self._view = self._build()
        self._model = to_qml(self._view)
        self.modelChanged.emit()

    def _get_model(self) -> dict:
        return self._model

    model = Property("QVariantMap", _get_model, notify=modelChanged)

    @Slot(str)
    def navigate(self, key: str) -> None:
        enabled = {item.key for item in self._view.nav if item.enabled} if self._view else set()
        if key in enabled:
            self.navigationRequested.emit(key)

    @Slot()
    def openDemand(self) -> None:
        self.navigationRequested.emit("flow")

    @Slot()
    def chooseMemory(self) -> None:
        self.memoryChoiceRequested.emit()

    @Slot()
    def useFoundBrain(self) -> None:
        self.foundBrainAccepted.emit()

    @Slot(str)
    def openDocument(self, path: str) -> None:
        self.documentRequested.emit(path)

    @Slot(str)
    def markReviewed(self, path: str) -> None:
        self.reviewed.emit(path)

    @Slot()
    def newBrain(self) -> None:
        self.newBrainRequested.emit()

    @Slot()
    def refresh(self) -> None:
        self.navigationRequested.emit("refresh")


def build_home(records_source: Callable[[], tuple], memory_source: Callable[[], object]) -> Callable[[], HomeViewModel]:
    return lambda: build_home_view_model(records_source(), memory_source())


def main_qml_url() -> QUrl:
    return QUrl.fromLocalFile(str(MAIN_QML))


def create_home_widget(bridge: HomeBridge, parent=None):
    """Return (widget, errors). widget is None when the QML could not be loaded,
    so the caller can fall back to the classic screen instead of showing a blank page."""
    return create_qml_widget("home", bridge, main_qml_url(), parent)


def create_qml_widget(name: str, bridge: QObject, url: QUrl, parent=None, image_providers=None):
    """Load a QML screen with `bridge` exposed as the context property `name`; (widget|None, errors).
    `image_providers` maps an id to a QQuickImageProvider (served as image://id/...)."""
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQuick import QQuickWindow, QSGRendererInterface
    from PySide6.QtQuickWidgets import QQuickWidget

    if QGuiApplication.platformName() == "offscreen" and QQuickWindow.sceneGraphBackend() != "software":
        # No GPU in headless runs (tests, renders): use Qt Quick's software renderer.
        # Set only once: a second screen asking again makes Qt warn.
        QQuickWindow.setGraphicsApi(QSGRendererInterface.GraphicsApi.Software)
    from PySide6.QtCore import Qt

    widget = QQuickWidget(parent)
    widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # keyboard users can Tab into the screen
    widget.setResizeMode(QQuickWidget.ResizeMode.SizeRootObjectToView)
    widget.rootContext().setContextProperty(name, bridge)
    for provider_id, provider in (image_providers or {}).items():
        widget.engine().addImageProvider(provider_id, provider)  # the engine takes ownership
    widget.setSource(url)
    if widget.status() != QQuickWidget.Status.Ready:
        errors = tuple(error.toString() for error in widget.errors())
        widget.deleteLater()
        return None, errors
    return widget, ()
