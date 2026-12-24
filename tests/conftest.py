import pytest


@pytest.fixture(autouse=True, scope="session")
def _leave_clipboard_empty():
    """Qt's offscreen clipboard crashes at exit if it still holds an image a test copied.
    (The real Windows clipboard does not; checked in 0.6e.)"""
    yield
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        return
    app = QApplication.instance()
    if app is not None:
        app.clipboard().clear()
        app.processEvents()
