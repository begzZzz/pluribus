"""1.0: the terminals and the demands work alone and together."""
import os
import threading
import time
from pathlib import Path

import pytest

from pluribus import conversar
from pluribus.desktop import app as desktop, projects
from pluribus.desktop.team_talk import PIPE_VARIABLE
from pluribus.orchestration.page import find_site, safe_name
from tests.fakes_ai import APPROVE, app, delivery, plan, pump
from tests.test_images_and_pages import PAGE, PNG
from tests.test_window_v1 import Bench as Window

SITE = ("=== arquivo: index.html ===\n<!DOCTYPE html><title>Loja</title><link href=\"css/e.css\"><a href=\"sobre.html\">s</a>\n"
        "=== arquivo: css/e.css ===\n```css\nb{color:red}\n```\n=== Arquivo: sobre.html ===\n<h1>Sobre</h1>\n"
        "=== arquivo: ../../fora.html ===\nx\n=== arquivo: C:\\x\\a.js ===\ny\n=== arquivo: virus.exe ===\nz")


# ----- a site of several files ---------------------------------------------------------------------

def test_a_site_of_several_files_is_read_and_strange_names_are_not():
    site = find_site(SITE)
    assert list(site) == ["index.html", "css/e.css", "sobre.html"] and site["css/e.css"] == "b{color:red}\n"
    assert find_site(PAGE) == {"index.html": PAGE} and find_site("um texto") is None
    assert find_site("=== arquivo: home.html ===\n<p>oi")["index.html"] == "<p>oi\n"
    for bad in ("../a.html", "/a.html", "a/../b.html", "con.html", ".env.txt", "a./b.html", "a.html:x.txt", "a.bat", "x" * 130 + ".js"):
        assert safe_name(bad) is None, bad
    assert safe_name("`./páginas/sobre nós.html`") == "páginas/sobre nós.html"


def test_projects_never_overwrite(tmp_path):
    first = projects.save_project(tmp_path, "Loja & Cia!", "faça", SITE, find_site(SITE), {"e1": PNG})
    second = projects.save_project(tmp_path, "Loja & Cia!", "faça", "só texto", None, {})
    assert (first.name, second.name) == ("loja-cia", "loja-cia-2")
    assert (first / "css" / "e.css").is_file() and (first / "imagem-e1.png").read_bytes() == PNG
    assert "css/e.css" in (first / "PROJETO.md").read_text(encoding="utf-8")
    assert (second / "entrega.md").read_text(encoding="utf-8") == "só texto\n"
    assert [projects.save_image(tmp_path, PNG).name for _ in range(2)] == ["imagem-1.png", "imagem-2.png"]
    assert projects.slug("///") == "projeto"


def test_the_newest_site_is_found_and_only_inside_the_folder(tmp_path):
    root = tmp_path / "terminais"
    old, new = root / "projetos" / "velho", root / "projetos" / "novo"
    (new / "css").mkdir(parents=True)
    old.mkdir()
    assert projects.latest_page(root) is None
    for number, path in enumerate((root / "index.html", old / "index.html", new / "index.html", new / "css" / "a.css")):
        path.write_text("x", encoding="utf-8")
        os.utime(path, (1000 + number, 1000 + number))
    assert projects.latest_page(root) == (new.resolve(), "index.html")
    os.utime(root / "index.html", (5000, 5000))
    assert projects.latest_page(root) == (root.resolve(), "index.html")
    assert projects.page_at(root, new) == (new.resolve(), "index.html")
    outside = tmp_path / "fora.html"
    outside.write_text("x", encoding="utf-8")
    assert projects.page_at(root, outside) is None and projects.page_at(root, root / ".." / "fora.html") is None
    assert projects.page_at(root, root / "projetos") is None


# ----- together ------------------------------------------------------------------------------------------

@pytest.fixture
def together(tmp_path, monkeypatch):
    environment = {}
    monkeypatch.setattr(desktop, "EXTRA_ENVIRONMENT", environment)
    b = Window(tmp_path)
    w = b.window
    w._let_terminals_talk(tmp_path / "terminais")
    monkeypatch.setenv(PIPE_VARIABLE, environment[PIPE_VARIABLE])
    b.ai.answer = lambda command, prompt: plan([("e1", "claude", "Faça", [], [])], ["gemini"]) if "Você é o CEO" in prompt \
        else APPROVE if "Rodada" in prompt else delivery(SITE)
    b.opened = []
    monkeypatch.setattr(w, "_open_site", lambda title, read_of, label, keep, home="index.html": b.opened.append((title, label, home)) or "")
    yield b
    w.flow_bridge.pauseAutomatic()
    w.close()


def _command(*arguments, until=None):
    """The real command, through the real pipe, while the app works."""
    got = []
    thread = threading.Thread(target=lambda: got.append(conversar.main(list(arguments), wait_s=15)))
    thread.start()
    end = time.monotonic() + 25
    while thread.is_alive() and time.monotonic() < end:
        pump(2)
        if until is not None and until():
            until = None
        time.sleep(0.005)
    return got[0]


def test_a_terminal_proposes_the_user_accepts_and_the_delivery_comes_back(together, tmp_path, capsys):
    b, w = together, together.window
    w.show_page("integrate")

    def accept():
        if not w.team_talk.pending():
            return False
        assert b.ai.asked == [] and w.toast.isVisible() and "uma loja" in w.toast.label.text()     # nothing before the click
        pump()
        b.item(w.canvas_page, "acceptDemandButton")
        w.canvas_bridge.answerDemand(True)
        return True
    assert _command("--de", "claude", "--demanda", "uma loja simples", until=accept) == 0
    said = capsys.readouterr().out
    assert "projetos/loja" in said and "css/e.css" in said
    folder = tmp_path / "terminais" / "projetos" / "loja"
    assert (folder / "sobre.html").is_file() and "uma loja simples" in (folder / "PROJETO.md").read_text(encoding="utf-8")
    assert w.flow_bridge.state["stage"] == "final" and w.flow_bridge.state["final"]["siteFiles"] == 3
    w.canvas_bridge.showTalk("terminais")
    assert [(m["from"], m["to"]) for m in w.canvas_bridge.team["messages"]] == [
        ("Claude", "Você"), ("Você", "Claude"), ("Time", "Claude")]


def test_the_user_says_no(together, capsys):
    b, w = together, together.window

    def refuse():
        if not w.team_talk.pending():
            return False
        assert not w.team_talk.propose_demand("outra")["ok"]           # one at a time
        w.canvas_bridge.answerDemand(False)
        return True
    assert _command("--demanda", "algo caro", until=refuse) == 1
    assert "preferiu não abrir" in capsys.readouterr().err and b.ai.asked == [] and w.team_talk.pending() == {}
    assert "sensíveis" in w.team_talk.propose_demand("CPF 529.982.247-25")["error"]


def test_a_demand_in_progress_is_never_replaced_and_leaving_it_is_told(together):
    b, w = together, together.window
    b.ai.hold = True
    w._start_demand("a primeira")
    first = w.flow_bridge.demand_id
    assert w.team_talk.propose_demand("a segunda", "codex")["ok"]
    w._accept_demand()
    assert w.flow_bridge.demand_id == first and "andamento" in w.toast.label.text() and w.team_talk.pending()
    w.flow_bridge.reset()
    w._accept_demand()
    assert w.flow_bridge.demand_id != first and not w.team_talk.pending()
    w.flow_bridge.reset()
    pump()
    assert "histórico" in w.team_talk.messages()[-1]["text"]


def test_going_on_in_the_terminal(together, tmp_path):
    b, w = together, together.window
    w._start_demand("uma loja")
    pump()
    w.show_page("flow")
    pump()
    b.item(w.flow_page, "moreFinal").picked.emit("terminal")
    assert w.current_page == "integrate" and (tmp_path / "terminais" / "projetos" / "loja" / "index.html").is_file()
    w.toast.action.click()
    assert app().clipboard().text() == "Continue o projeto da pasta projetos/loja. Comece lendo o PROJETO.md."


def test_pages_and_images_of_the_terminals(together, tmp_path, capsys):
    b, w = together, together.window
    folder = tmp_path / "terminais"
    w._run_latest()
    assert "Não achei uma página" in w.toast.label.text() and b.opened == []
    (folder / "projetos" / "site").mkdir(parents=True)
    (folder / "projetos" / "site" / "index.html").write_text(PAGE, encoding="utf-8")
    w.canvas_bridge.runSite()
    assert _command("--rodar", str(folder / "projetos" / "site")) == 0
    assert b.opened == [("site", "Abrir pasta", "index.html")] * 2
    assert _command("--rodar", str(tmp_path)) == 1 and "dentro da pasta dos terminais" in capsys.readouterr().err
    w._image_to_terminal(PNG)
    assert (folder / "imagens" / "imagem-1.png").read_bytes() == PNG and "imagens/imagem-1.png" in w.toast.label.text()
    w._image_to_terminal(None)
    assert "Não achei uma imagem" in w.toast.label.text()


def test_the_folder_explains_the_new_commands(together, tmp_path):
    text = (tmp_path / "terminais" / "CLAUDE.md").read_text(encoding="utf-8")
    assert "--demanda" in text and "--rodar" in text and "imagens/" in text and "clicar em **Começar**" in text


def test_a_terminal_gets_an_image_and_shows_it_to_another_ia(together, tmp_path, capsys):
    b, w = together, together.window
    folder = tmp_path / "terminais"
    b.ai.answer = lambda command, prompt: PNG if "Use a sua ferramenta de gerar imagens" in prompt else "Gostei."
    assert _command("--de", "claude", "--imagem", "uma", "cafeteria") == 0
    assert "imagens/imagem-1.png" in capsys.readouterr().out
    assert (folder / "imagens" / "imagem-1.png").read_bytes() == PNG and b.ai.runners[-1].draws
    assert _command("--de", "claude", "--para", "codex", "--anexar", str(folder / "imagens" / "imagem-1.png"), "o que acha?") == 0
    assert "Gostei." in capsys.readouterr().out and [name for name, _ in b.ai.runners[-1].images] == ["imagem.png"]
    pictures = [message.get("image", "") for message in w.team_talk.messages()]
    assert len(pictures) == 4 and not pictures[0] and pictures[1] == pictures[2] and pictures[1].endswith("imagem-1.png")
    # Gemini cannot see; nothing outside the folder goes; and the plan of the user has a limit.
    asked = len(b.ai.asked)
    (tmp_path / "fora.png").write_bytes(PNG)
    assert "descreva" in w.team_talk.ask("agy", "veja", image=str(folder / "imagens" / "imagem-1.png"))["error"]
    assert "pasta dos terminais" in w.team_talk.ask("codex", "veja", image=str(tmp_path / "fora.png"))["error"]
    from pluribus.desktop import team_talk
    for _ in range(team_talk.MAX_IMAGES - 1):
        assert w.team_talk.handle("talk_image", {"text": "outra", "from": "codex"})["ok"]
        pump(5)
    assert "Limite" in w.team_talk.handle("talk_image", {"text": "outra", "from": "codex"})["error"]
    assert len(b.ai.asked) == asked + team_talk.MAX_IMAGES - 1
