"""1.0: the first opening (brain, then IAs) and an Inbox that lists only what really waits."""
from pathlib import Path

from PySide6.QtTest import QTest

from pluribus.desktop import app as desktop
from pluribus.desktop.connections import INSTALL
from pluribus.desktop.first_steps import FirstSteps, find_brain, script
from pluribus.memory import MemoryService
from pluribus.memory.pending import Reviewed, document_title, is_empty_box, pending_items
from pluribus.settings import UserSettings
from tests.fakes_ai import FakeAi, pump
from tests.test_brain_keeper import _snapshot
from tests.test_window_v1 import Bench

BOX = "# Capturas para revisar\n\n## Modelo de captura\n\n- Data:\n\n## Capturas\n\nNenhuma captura pendente na criação do cérebro.\n"
PAGE = "# <!DOCTYPE html\n\nOrigem: x\n\n<!DOCTYPE html>\n<html><head><title>Café Aurora | Cafeteria</title></head></html>\n"
NAMES = {"claude": "Claude", "chatgpt": "ChatGPT", "gemini": "Gemini"}


# ----- the Inbox -------------------------------------------------------------------------------------------

def test_an_empty_box_is_not_pending_and_titles_are_words():
    assert is_empty_box(BOX) and is_empty_box(BOX.split("Nenhuma")[0]) and not is_empty_box("# Nota\n\ntexto")
    assert not is_empty_box(BOX + "\n- Data: 24/12, fato novo\n")
    assert document_title("06-Inbox/pluribus-2026-12-24-doctype-html.md", PAGE) == "Café Aurora | Cafeteria (página)"
    assert document_title("06-Inbox/pluribus-2026-12-24-nota.md", "sem título") == "nota"


def test_reviewed_leaves_the_list_without_touching_the_memory(tmp_path):
    b = Bench(tmp_path)
    w, inbox = b.window, tmp_path / "Cerebro/06-Inbox"
    (inbox / "capturas-para-revisar.md").write_text(BOX, encoding="utf-8")
    (inbox / "pluribus-2026-12-24-doctype-html.md").write_text(PAGE, encoding="utf-8")
    w._reload_home()
    pump()
    assert w.home_bridge.view.inbox.items == ("Café Aurora | Cafeteria (página)",) and "Inbox: 1 pendente" in _refreshed(w)
    b.click(w.home, "inboxItem")
    assert w.current_page == "memory" and "<title>" in w.viewer.toPlainText()
    w.show_page("home")
    QTest.qWait(100)                                                # the page takes its place before the click
    before = _snapshot(tmp_path / "Cerebro")
    b.click(w.home, "inboxDone")
    assert w.home_bridge.view.inbox.total == 0 and _snapshot(tmp_path / "Cerebro") == before
    w.toast.action.click()
    assert w.home_bridge.view.inbox.total == 1
    b.click(w.home, "inboxDone")
    w.close()
    w = b.window = b.open()
    assert w.home_bridge.view.inbox.total == 0                      # remembered
    (inbox / "pluribus-2026-12-24-doctype-html.md").write_text(PAGE + "mudou", encoding="utf-8")
    w._reload_home()
    assert w.home_bridge.view.inbox.total == 1                      # and back if it changes
    w.close()


def _refreshed(w):
    w._refresh_memory()
    return w.integrity.text()


def test_damaged_state_counts_as_nothing_reviewed(tmp_path):
    (tmp_path / "r.json").write_text("[1", encoding="utf-8")
    assert Reviewed(tmp_path / "r.json")._known == {} and pending_items(MemoryService(None)) == ()


def test_a_delivery_saved_gets_the_name_of_the_demand_and_a_place(tmp_path):
    b = Bench(tmp_path)
    w = b.window
    w._start_demand("Site da cafeteria Aurora")
    pump(200)
    session = w.flow_bridge.session
    session.edit("<!DOCTYPE html>\n<html><body>(11) 99999-1234</body></html>")
    b.ai.installed.clear()
    w.ai.refresh()
    w.flow_bridge.keepFinal()
    w.toast.action.click()                     # it has a phone: the second click
    pump()
    saved = tmp_path / "Cerebro/03-Projetos/site-da-cafeteria-aurora.md"
    text = saved.read_text(encoding="utf-8")
    assert text.startswith("# Site da cafeteria Aurora\n") and "```html\n<!DOCTYPE html>" in text
    w.close()


# ----- the first opening --------------------------------------------------------------------------------------

def _first(tmp_path, monkeypatch):
    b = Bench(tmp_path)
    b.window.close()
    b.store.save(UserSettings())
    docs = tmp_path / "Documentos"
    docs.mkdir(exist_ok=True)
    monkeypatch.setattr(desktop, "documents_folder", lambda: docs)
    b.window = b.open()
    return b, docs


def test_from_no_brain_to_the_ias(tmp_path, monkeypatch):
    b, docs = _first(tmp_path, monkeypatch)
    w = b.window
    assert b.item(w.home, "firstTitle").property("text") == "Você já tem a pasta do cérebro?"
    b.click(w.home, "newBrainButton")
    assert (docs / "Cerebro/00-Inicio.md").is_file() and w.memory.configured
    assert not w.first_steps.state["open"]                          # first, the question about reading
    w.reading_box.buttons()[0].click()
    pump()
    assert w.first_steps.state["open"] and len(b.ai.asked) == 0       # nothing is asked to an IA by itself
    b.click(w.home, "setupCheck")
    pump()
    assert w.first_steps.state["ready"] == 3
    b.click(w.home, "setupDone")
    assert not w.first_steps.state["open"]
    w.close()
    w = b.window = b.open()
    assert not w.first_steps.state["open"] and not w.home_bridge.view.first_run
    w.show_settings()
    w.connections_box.connect_button.click()
    assert w.current_page == "home" and w.first_steps.state["open"]
    w.close()


def test_a_brain_already_in_documents_is_found(tmp_path, monkeypatch):
    b, docs = _first(tmp_path, monkeypatch)
    b.window.close()
    (docs / "Cerebro-Meu/01-Perfil").mkdir(parents=True)
    (docs / "Cerebro-Meu/00-Inicio.md").write_text("# Meu", encoding="utf-8")
    (docs / "Cerebro-Meu/01-Perfil/contexto-definitivo.md").write_text("# Eu", encoding="utf-8")
    assert find_brain(docs) == docs / "Cerebro-Meu" and find_brain(tmp_path / "nada") is None
    w = b.window = b.open()
    b.click(w.home, "useFoundButton")
    assert w.memory.root == docs / "Cerebro-Meu"
    w.close()


class Window:
    code = None

    def poll(self):
        return self.code


def test_signing_in_opens_the_official_program_and_checks_after(tmp_path):
    ai, opened, keys = FakeAi(lambda command, prompt: "pronto", installed=("codex", "claude")), [], set()

    def terminal(text):
        opened.append((text, Window()))
        return opened[-1][1]
    steps = FirstSteps(ai.service, lambda: NAMES, keys.add, keys.__contains__, terminal)
    steps.show()
    rows = {row["id"]: row for row in steps.state["ias"]}
    assert (rows["claude"]["action"], rows["chatgpt"]["action"], rows["gemini"]["action"]) == ("Usar chave de API", "Entrar", "Instalar e entrar")
    steps.connect_ia("chatgpt")
    steps.connect_ia("chatgpt")                     # one window is enough
    assert len(opened) == 1 and "codex login" in opened[0][0] and "irm" not in opened[0][0]
    steps._look()
    assert ai.asked == [] and steps.state["ias"][1]["state"] == "window"
    opened[0][1].code = 0
    steps._look()
    pump()
    assert steps.state["ias"][1]["state"] == "verified" and not steps._watch.isActive()
    steps.connect_ia("gemini")
    assert INSTALL["gemini"][1] in opened[1][0] and opened[1][0].index("irm") < opened[1][0].index("; agy")
    ai.installed.add("agy")
    opened[1][1].code = 1                           # the user closed the window: the answer of the IA is what counts
    steps._look()
    pump()
    assert steps.state["ias"][2]["state"] == "verified"
    steps.connect_ia("claude")                      # never the login of Claude: only the key
    pump()
    assert len(opened) == 2 and keys == {"claude"} and steps.state["ias"][0]["state"] == "verified"
    steps.connect_ia("outra")
    steps.close()


def test_without_powershell_it_says_so():
    def broken(_text):
        raise FileNotFoundError("powershell.exe")
    steps = FirstSteps(FakeAi(None, installed=()).service, lambda: NAMES, print, lambda _pid: False, broken)
    steps.show()
    steps.connect_ia("gemini")
    assert "manual" in steps.state["error"] and not steps._windows
    assert "claude" not in script("claude", False).split("iex")[1].lower().replace("pluribus", "")
