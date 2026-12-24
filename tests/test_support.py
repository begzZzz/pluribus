"""1.0: the coffee for the author. One window after hours of use, and Pluribus never moves money."""
from PySide6.QtWidgets import QApplication

from pluribus.desktop import app as desktop, support
from tests.fakes_ai import pump
from tests.test_window_v1 import Bench

KEY = "123e4567-e89b-42d3-a456-426614174000"


def test_only_a_random_key_and_the_real_paypal(monkeypatch):
    for wrong in ("", "123.456.789-09", "+5511999991234", "eu@exemplo.com", KEY.upper(), KEY + "x"):     # never a personal document
        monkeypatch.setattr(support, "PIX_KEY", wrong)
        assert support.pix_key() == "", wrong
    monkeypatch.setattr(support, "PIX_KEY", KEY)
    assert support.pix_key() == KEY
    for link, good in (("https://paypal.me/fulano", True), ("https://www.paypal.com/donate/?hosted_button_id=ABC123", True),
                       ("http://paypal.me/fulano", False), ("https://paypal.me.golpe.com/x", False), ("", False)):
        monkeypatch.setattr(support, "PAYPAL", link)
        assert bool(support.paypal()) is good, link


def test_the_app_ships_with_the_pix_only():
    assert support.pix_key() == support.PIX_KEY != "" and support.paypal() == "" and support.available()


def test_the_hours_and_the_two_times(tmp_path):
    assert (support.FIRST, support.AGAIN) == (8 * 60, 40 * 60)
    file = tmp_path / "uso.json"
    usage = support.Usage(file)
    for _ in range(support.FIRST - 1):
        usage.add_minute()
    assert not usage.due()
    usage = support.Usage(file)                 # closed and opened: it goes on counting
    usage.add_minute()
    assert usage.due()
    usage.asked()
    assert not usage.due() and not usage.settled
    for _ in range(support.AGAIN - support.FIRST):
        usage.add_minute()
    assert usage.due()
    usage.asked()
    assert usage.settled and not support.Usage(file).due()
    file.write_text('{"minutes": "x", "asked": -', encoding="utf-8")
    assert not support.Usage(file).due()


def _minute(w, monkeypatch, active=True):
    monkeypatch.setattr(w, "isActiveWindow", lambda: active)
    w._count_use()
    pump()


def test_the_invitation_comes_once_and_never_in_the_middle_of_something(tmp_path, monkeypatch):
    monkeypatch.setattr(support, "PIX_KEY", KEY)
    monkeypatch.setattr(support, "PAYPAL", "https://paypal.me/fulano")
    monkeypatch.setattr(support, "FIRST", 2)
    opened = []
    monkeypatch.setattr(desktop.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True)
    b = Bench(tmp_path)
    w = b.window
    for _ in range(5):
        _minute(w, monkeypatch, active=False)       # the user is in another program
    assert w.usage._state["minutes"] == 0
    b.ai.hold = True
    w.assistant.send("Explique o que é compostagem")
    pump()
    for _ in range(3):
        _minute(w, monkeypatch)
    assert not hasattr(w, "coffee_box")             # an IA is answering
    b.ai.turns[-1].finish()
    pump()
    _minute(w, monkeypatch)
    buttons = {button.text().replace("&", ""): button for button in w.coffee_box.buttons()}
    assert set(buttons) == {"Copiar chave Pix", "Abrir o PayPal", "Agora não"} and "cafezinho" in w.coffee_box.informativeText()
    buttons["Copiar chave Pix"].click()
    pump()
    assert QApplication.clipboard().text() == KEY and "banco" in w.toast.label.text() and opened == []
    assert w.usage.settled and not w._usage_timer.isActive()
    w.close()
    w = b.window = b.open()
    assert not w._usage_timer.isActive()
    w.close()


def test_without_a_key_nothing_appears(tmp_path, monkeypatch):
    monkeypatch.setattr(support, "PIX_KEY", "")
    monkeypatch.setattr(support, "PAYPAL", "")
    monkeypatch.setattr(support, "FIRST", 1)
    b = Bench(tmp_path)
    for _ in range(3):
        _minute(b.window, monkeypatch)
    assert not hasattr(b.window, "coffee_box") and not b.window.usage.settled
    b.window.close()


def test_the_public_page_has_the_address():
    import importlib.util
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    if not (root / "tools/publicar.py").is_file():
        return                      # the public copy does not have it
    spec = importlib.util.spec_from_file_location("publicar", root / "tools/publicar.py")
    publish = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(publish)
    done = publish.filled("pagina/index.html", (root / "pagina/index.html").read_bytes(), "https://github.com/a/b").decode()
    assert "@" not in done.split("<body>")[1] and "https://github.com/a/b/releases/latest" in done and "cafezinho" not in done
    assert publish.main(root / "nao-existe", "", []) == 2
