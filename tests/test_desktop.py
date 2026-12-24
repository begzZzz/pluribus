import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel

from pluribus.desktop.app import MainWindow
from pluribus.memory import MemoryService
from pluribus.memory.service import ENTRY_FILE, PRIMARY_CONTEXT, THEME_FOLDERS
from pluribus.settings import InMemorySettingsStore, SettingsStore, UserSettings


def _structured_memory(root: Path) -> Path:
    for folder in THEME_FOLDERS:
        (root / folder).mkdir()
        (root / folder / "nota.md").write_text("nota", encoding="utf-8")
    (root / ENTRY_FILE).write_text("Guia", encoding="utf-8")
    (root / PRIMARY_CONTEXT).write_text("Perfil", encoding="utf-8")
    return root


def test_main_window_structure_and_branding(tmp_path: Path):
    # Uses a test memory: the suite must never read the owner's real memory folder.
    app = QApplication.instance() or QApplication([])
    window = MainWindow(MemoryService(_structured_memory(tmp_path)))
    assert window.windowTitle() == "PLURIBUS — Central de Inteligência Pessoal"
    labels = [label.text() for label in window.findChildren(QLabel)]
    nav_labels = [button.text() for button in window.nav_buttons.values()]
    assert window.home_is_qml, window.home_load_errors
    assert "PLURIBUS" in labels
    assert nav_labels == ["Início", "Demandas", "Integrar IAs", "Inteligências", "Cérebro", "Configurações"]
    assert "Agentes conectados" not in " ".join(labels)
    assert "#100d18" in window.styleSheet()
    assert window.integrity.text().startswith("Estrutura reconhecida")
    assert window.tree.topLevelItemCount() == 9
    assert len(window.adapters) == 4
    window.show()
    app.processEvents()
    window.nav_buttons["memory"].click()
    assert window.memory_page.isVisible() and window.nav_buttons["memory"].isChecked()
    window.nav_buttons["intelligences"].click()
    assert window.intelligence_page.isVisible() and not window.memory_page.isVisible()
    assert len(window.adapter_status) == 4
    window.nav_buttons["settings"].click()
    assert window.settings_page.isVisible() and not window.intelligence_page.isVisible()
    window.nav_buttons["home"].click()
    assert window.home.isVisible() and not window.settings_page.isVisible()
    window.close()


def test_window_without_memory_shows_first_use_and_touches_no_real_folder(monkeypatch):
    monkeypatch.delenv("PLURIBUS_MEMORY_PATH", raising=False)
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    assert not window.memory.configured
    assert window.memory.root is None
    assert window.integrity.text().startswith("Nenhuma memória escolhida")
    assert window.tree.topLevelItemCount() == 0
    assert window.path_edit.text() == ""
    window.close()


def test_connecting_memory_saves_choice_only_for_existing_folder(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("PLURIBUS_MEMORY_PATH", raising=False)
    store = SettingsStore(tmp_path / "config" / "settings.json")
    memory_dir = tmp_path / "minha-memoria"
    (memory_dir / "Trabalho").mkdir(parents=True)
    (memory_dir / "Trabalho" / "a.md").write_text("a", encoding="utf-8")
    app = QApplication.instance() or QApplication([])
    window = MainWindow(settings_store=store)
    window.path_edit.setText(str(tmp_path / "nao-existe"))
    window._connect_memory_path()
    assert store.load().settings.memory_path is None
    window.path_edit.setText(str(memory_dir))
    window._connect_memory_path()
    assert store.load().settings.memory_path == str(memory_dir)
    window.close()
    reopened = MainWindow(settings_store=store)
    assert reopened.memory.root == memory_dir
    assert reopened.memory.layout.name == "generic"
    assert reopened.tree.topLevelItemCount() == 1
    reopened.close()


def test_in_memory_store_never_writes_files(tmp_path: Path):
    store = InMemorySettingsStore(UserSettings(memory_path=str(tmp_path)))
    app = QApplication.instance() or QApplication([])
    window = MainWindow(settings_store=store)
    assert window.memory.root == tmp_path
    window.close()
    assert list(tmp_path.iterdir()) == []


def test_memory_browser_opens_selected_markdown(tmp_path: Path):
    (tmp_path / "01-Perfil").mkdir()
    (tmp_path / "01-Perfil" / "contexto-definitivo.md").write_text(
        "Conteúdo de teste local", encoding="utf-8"
    )
    app = QApplication.instance() or QApplication([])
    window = MainWindow(MemoryService(tmp_path))
    window.show()
    window.nav_buttons["memory"].click()
    folder = window.tree.topLevelItem(0)
    document = folder.child(0)
    window.tree.setCurrentItem(document)
    app.processEvents()
    assert "Conteúdo de teste local" in window.viewer.toMarkdown()
    window.close()


def test_the_app_icon_is_there_in_small_and_large_sizes():
    from PySide6.QtGui import QIcon
    from pluribus.desktop.app import APP_ICON
    QApplication.instance() or QApplication([])
    widths = {size.width() for size in QIcon(str(APP_ICON)).availableSizes()}
    assert {16, 32, 48, 256} <= widths
