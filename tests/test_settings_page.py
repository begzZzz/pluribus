"""0.5d: Configurações page."""
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from pluribus.desktop.app import MainWindow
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
    return IntelligenceCatalogService(desktop_discovery_provider=NotFound())


def _texts(widget) -> str:
    return " | ".join(label.text() for label in widget.findChildren(QLabel) if label.text())


def test_settings_page_shows_memory_folder_name_and_where_settings_live(tmp_path: Path):
    _app()
    memory_dir = tmp_path / "minha-memoria"
    memory_dir.mkdir()
    window = MainWindow(MemoryService(memory_dir), _service(), SettingsStore(tmp_path / "cfg" / "settings.json"),
                        system_animations_disabled=lambda: None)
    window.show_settings()
    text = _texts(window.settings_page)
    assert "Pasta: minha-memoria" in text
    assert str(tmp_path) not in text  # only the folder name
    assert "Neste PC" in text and "nada é enviado" in text
    assert window.settings_page.isAncestorOf(window.reduce_motion_check)
    assert not window.system_motion_note.isVisibleTo(window.settings_page)
    assert not window.settings_problem_label.isVisibleTo(window.settings_page)
    window.close()


def test_settings_page_without_memory_and_in_memory_store(monkeypatch):
    monkeypatch.delenv("PLURIBUS_MEMORY_PATH", raising=False)
    _app()
    window = MainWindow(intelligence_service=_service(), system_animations_disabled=lambda: True)
    text = _texts(window.settings_page)
    assert "Pasta: nenhuma escolhida" in text
    assert "Nesta sessão nada é salvo." in text
    assert window.system_motion_note.isVisibleTo(window.settings_page)
    window.close()


def test_damaged_settings_file_is_reported_on_settings_page(tmp_path: Path):
    _app()
    path = tmp_path / "settings.json"
    path.write_text("{ isto não é json", encoding="utf-8")
    window = MainWindow(MemoryService(tmp_path), _service(), SettingsStore(path),
                        system_animations_disabled=lambda: None)
    assert window.settings_problem_label.isVisibleTo(window.settings_page)
    assert "valores padrão" in window.settings_problem_label.text()
    window.close()


def test_memory_page_offers_use_folder_not_connect(tmp_path: Path):
    _app()
    window = MainWindow(MemoryService(tmp_path), _service(), system_animations_disabled=lambda: None)
    labels = [button.text() for button in window.memory_page.findChildren(QPushButton)]
    assert "Usar esta pasta" in labels
    assert not any("conect" in label.casefold() for label in labels)
    window.close()
