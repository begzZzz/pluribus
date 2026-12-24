"""0.5d: keyboard navigation on the QML home and WCAG contrast of the theme."""
import os
import re
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from pluribus.desktop.app import MainWindow
from pluribus.desktop.home import QML_DIR
from pluribus.intelligences.contracts import DesktopDiscoveryScan
from pluribus.intelligences.models import DiscoveryState as D
from pluribus.intelligences.service import IntelligenceCatalogService
from pluribus.memory import MemoryService


class NotFound:
    def discover(self, config):
        return DesktopDiscoveryScan(D.NOT_FOUND, D.NOT_FOUND)


def _app():
    return QApplication.instance() or QApplication([])


def _window(memory: MemoryService) -> MainWindow:
    window = MainWindow(memory, IntelligenceCatalogService(desktop_discovery_provider=NotFound()),
                        system_animations_disabled=lambda: True)
    window.show()
    window.activateWindow()
    window.home.setFocus()
    _app().processEvents()
    return window


def _focus_name(window) -> str:
    item = window.home.quickWindow().activeFocusItem()
    return item.objectName() if item is not None else ""


def _tab_cycle(window, presses: int = 20) -> list[str]:
    names = []
    for _ in range(presses):
        QTest.keyClick(window.home, Qt.Key.Key_Tab)
        _app().processEvents()
        names.append(_focus_name(window))
    return names


def _memory(root: Path) -> MemoryService:
    for folder in ("Trabalho", "Inbox"):
        (root / folder).mkdir()
        (root / folder / "nota.md").write_text("x", encoding="utf-8")
    return MemoryService(root)


def test_tab_reaches_every_enabled_control(tmp_path):
    _app()
    window = _window(_memory(tmp_path))
    names = set(_tab_cycle(window))
    for expected in ("nav-home", "nav-flow", "nav-integrate", "nav-intelligences", "nav-memory",
                     "nav-settings", "ia-auto", "historyButton", "suggestion", "attachButton", "assistantInput",
                     "refreshButton", "inboxLink", "openDemandButton"):
        assert expected in names, (expected, names)
    assert "chooseMemoryButton" not in names  # only offered on first use
    window.close()


def test_enter_on_focused_item_navigates(tmp_path):
    _app()
    window = _window(_memory(tmp_path))
    for _ in range(12):
        QTest.keyClick(window.home, Qt.Key.Key_Tab)
        _app().processEvents()
        if _focus_name(window) == "nav-intelligences":
            break
    assert _focus_name(window) == "nav-intelligences"
    QTest.keyClick(window.home, Qt.Key.Key_Return)
    _app().processEvents()
    assert window.intelligence_page.isVisible()
    window.close()


def test_first_use_button_is_reachable_by_keyboard(monkeypatch):
    monkeypatch.delenv("PLURIBUS_MEMORY_PATH", raising=False)
    _app()
    window = _window(MemoryService(None))
    assert "chooseMemoryButton" in set(_tab_cycle(window))
    window.close()


# ---- contrast -------------------------------------------------------------

def _luminance(hex_color: str) -> float:
    channels = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(a: str, b: str) -> float:
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_theme_text_colors_meet_wcag_aa_on_page_and_cards():
    theme = (QML_DIR / "Theme.qml").read_text(encoding="utf-8")
    colors = dict(re.findall(r'property color (\w+): "(#[0-9a-fA-F]{6})"', theme))
    page, card_top = colors["bg"], "#2b1c4a"  # card gradient top, the lightest card shade
    for name in ("text", "textMuted", "textDim", "link", "ok", "warning", "error", "neutral"):
        for background in (page, card_top):
            if name == "neutral" and background == card_top:
                continue  # neutral is only used for status dots (graphics need 3:1)
            assert _contrast(colors[name], background) >= 4.5, (name, background)
    assert _contrast(colors["neutral"], card_top) >= 3.0
    assert _contrast(colors["violet"], card_top) >= 3.0  # icons
