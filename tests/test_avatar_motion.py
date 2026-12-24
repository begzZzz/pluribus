"""0.5c: neural avatar, "reduzir animações" and pausing when the home is not on screen."""
import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtQuick import QQuickItem
from PySide6.QtWidgets import QApplication

from pluribus.desktop.app import MainWindow
from pluribus.desktop.home import HomeBridge
from pluribus.desktop.system_prefs import effective_reduce_motion, windows_animations_disabled
from pluribus.desktop.viewmodels import build_home_view_model
from pluribus.intelligences.contracts import DesktopDiscoveryScan
from pluribus.intelligences.models import DiscoveryState as D
from pluribus.intelligences.service import IntelligenceCatalogService
from pluribus.memory import MemoryService
from pluribus.settings import SettingsStore


class NotFound:
    def discover(self, config):
        return DesktopDiscoveryScan(D.NOT_FOUND, D.NOT_FOUND)


def _app():
    return QApplication.instance() or QApplication([])


def _service():
    service = IntelligenceCatalogService(desktop_discovery_provider=NotFound())
    service.refresh()
    return service


def _memory(root: Path) -> MemoryService:
    (root / "Trabalho").mkdir()
    (root / "Trabalho" / "a.md").write_text("a", encoding="utf-8")
    return MemoryService(root)


def _pump(seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        _app().processEvents()
        time.sleep(0.01)


def _avatar(window) -> QQuickItem:
    item = window.home.rootObject().findChild(QQuickItem, "avatar")
    assert item is not None
    return item


def _window(tmp_path, **kwargs):
    return MainWindow(_memory(tmp_path), _service(), system_animations_disabled=lambda: None, **kwargs)


def test_effective_reduce_motion_follows_user_or_windows():
    assert effective_reduce_motion(False, None) is False
    assert effective_reduce_motion(False, False) is False
    assert effective_reduce_motion(True, None) is True
    assert effective_reduce_motion(False, True) is True  # Windows animations off wins
    assert windows_animations_disabled() in (True, False, None)


def test_bridge_exposes_motion_state(tmp_path):
    _app()
    bridge = HomeBridge(lambda: build_home_view_model(_service().catalog.all(), _memory(tmp_path)))
    changes = []
    bridge.motionChanged.connect(lambda: changes.append(1))
    assert bridge.active is False and bridge.reduceMotion is False and not bridge.animating
    bridge.set_active(True)
    assert bridge.animating
    bridge.set_reduce_motion(True)
    assert not bridge.animating
    bridge.set_reduce_motion(True)  # no change, no signal
    assert len(changes) == 2


def test_avatar_moves_only_while_home_is_on_screen(tmp_path):
    _app()
    window = _window(tmp_path)
    assert window.home_is_qml, window.home_load_errors
    window.show()
    _pump(0.3)
    avatar = _avatar(window)
    assert window.home_bridge.active and avatar.property("animate") is True
    before = avatar.property("t")
    _pump(0.3)
    assert avatar.property("t") > before

    window.show_intelligences()
    assert window.home_bridge.active is False and avatar.property("animate") is False
    frozen = avatar.property("t")
    _pump(0.2)
    assert avatar.property("t") == frozen

    window.show_home()
    assert window.home_bridge.active is True
    window.close()


def test_reduce_motion_choice_stops_avatar_and_is_saved(tmp_path):
    _app()
    memory_root = tmp_path / "memoria"
    memory_root.mkdir()
    store = SettingsStore(tmp_path / "cfg" / "settings.json")
    window = _window(memory_root, settings_store=store)
    window.show()
    _pump(0.1)
    avatar = _avatar(window)
    window.reduce_motion_check.setChecked(True)
    assert store.load().settings.reduce_motion is True
    assert window.home_bridge.reduceMotion is True and avatar.property("animate") is False
    frozen = avatar.property("t")
    _pump(0.2)
    assert avatar.property("t") == frozen
    window.close()

    reopened = MainWindow(MemoryService(memory_root), _service(), settings_store=store,
                          system_animations_disabled=lambda: None)
    assert reopened.reduce_motion_check.isChecked()
    assert reopened.home_bridge.reduceMotion is True
    reopened.close()


def test_windows_animations_off_reduces_motion_even_if_user_did_not_ask(tmp_path):
    _app()
    window = MainWindow(_memory(tmp_path), _service(), system_animations_disabled=lambda: True)
    assert window.settings.reduce_motion is False
    assert window.home_bridge.reduceMotion is True
    window.close()
