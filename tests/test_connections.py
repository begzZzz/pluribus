"""1.0: API keys, the test of all connections, a new brain, and the manual."""
import re
import sys
from datetime import date

import pytest

from pluribus.desktop import connections, conversations as conv
from pluribus.memory import MemoryService
from pluribus.memory.starter import create_brain
from tests.fakes_ai import app, pump
from tests.test_conversations import _run
from tests.test_images_and_pages import PNG
from tests.test_window_v1 import Bench

KEY = "sk-ant-" + "x1" * 20
SHOW = "import os,json; print(json.dumps({'is_error':False,'result':str(os.environ.get('ANTHROPIC_API_KEY'))}))"


@pytest.fixture(autouse=True)
def no_keys():
    yield
    conv.use_keys(lambda command: "")


# ----- the keys -----

def test_a_key_is_used_only_when_the_user_chose_it(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "do-windows")
    assert _run(SHOW)[1] == [("None", "")]                       # what is in Windows is never used by accident
    conv.use_keys({"claude": KEY}.get)
    assert _run(SHOW)[1] == [(KEY, "")]
    codex = "import os; open('resposta.txt','w').write(str(os.environ.get('CODEX_API_KEY')))"
    conv.use_keys(lambda command: KEY if command == "codex" else "")
    assert _run(codex, "codex")[1] == [(KEY, "")]
    got = _run(codex, "codex", draws=True)[1]                    # images go by the ChatGPT login
    assert KEY not in str(got) and "None" in got[0][1]


def test_the_key_is_kept_in_the_vault_and_can_be_taken_back(tmp_path, monkeypatch):
    from pluribus.desktop import app as desktop
    b = Bench(tmp_path)
    w = b.window
    typed = []
    monkeypatch.setattr(desktop.QInputDialog, "getText", staticmethod(lambda *a, **k: typed.pop(0)))
    assert set(w.key_buttons) == {"claude", "chatgpt"} and w.key_buttons["claude"].text() == "Usar chave de API…"
    typed[:] = [("", True), (KEY, False), ("com espaço dentro da chave", True)]
    for _ in range(3):
        w.key_buttons["claude"].click()
    assert w.secrets.get("claude-api") == "" and "não parece uma chave" in w.toast.label.text()
    typed.append((f" {KEY}\n", True))
    w.key_buttons["claude"].click()
    pump()
    assert w.secrets.get("claude-api") == KEY and conv._key_of("claude") == KEY and conv._key_of("codex") == ""
    assert "cobrada por uso" in w.cli_labels["claude"].text() and w.key_buttons["claude"].text() == "Voltar ao login"
    assert b.ai.asked[-1][0] == "claude"                          # tested at once
    assert KEY not in (tmp_path / "dados/settings.json").read_text(encoding="utf-8")
    w.key_buttons["claude"].click()
    pump()
    assert w.secrets.get("claude-api") == "" and conv._key_of("claude") == ""
    w.close()


# ----- testing everything -----

def _check(w, image=False):
    w.connections_box.image_check.setChecked(image)
    w.connections_box.test_button.click()
    pump()
    return {key: result.state for key, result in w.connections_box.check.results.items()}


def test_all_connections_at_once(tmp_path):
    b = Bench(tmp_path)
    w = b.window

    def answer(command, prompt):
        if command == "agy":
            raise RuntimeError("sem login")
        return PNG if "ferramenta de gerar imagens" in prompt else "pronto"
    b.ai.answer = answer
    assert b.ai.asked == [] and not w.connections_box.check.results                  # nothing before the click
    states = _check(w)
    assert states["claude"] == states["chatgpt"] == "ok" and states["gemini"] == "falha" and states["cerebro"] == "ok"
    assert states["imagem"] == states["muse"] == states["elevenlabs"] == "info" and len(b.ai.asked) == 3
    report = w.connections_box.check.report()
    assert "Gemini: Não funciona. sem login" in report and "Cerebro" not in report and str(tmp_path) not in report
    assert "Como resolver" in w.connections_box.labels["gemini"].text() and "agy" in w.connections_box.labels["gemini"].text()
    w.connections_box.copy_button.click()
    assert app().clipboard().text() == report
    assert _check(w, image=True)["imagem"] == "ok"
    b.ai.installed.clear()
    states = _check(w)
    assert states["claude"] == "info" and "install.ps1" in w.connections_box.labels["claude"].text()
    w.close()


def test_a_second_click_does_not_ask_twice(tmp_path):
    b = Bench(tmp_path)
    b.ai.hold = True
    box = b.window.connections_box
    box.test_button.click()
    pump()
    box.check.start()
    pump()
    assert len(b.ai.asked) == 3 and not box.test_button.isEnabled() and box.copy_button.isHidden()
    for turn in b.ai.turns:
        turn.finish()
    assert not box.check.running and box.test_button.isEnabled()
    b.window.close()


# ----- a new brain -----

def test_a_new_brain_is_understood_and_never_overwrites(tmp_path):
    root = create_brain(tmp_path, date(2026, 12, 23))
    memory = MemoryService(root)
    assert memory.status().root_exists and memory.layout.name == "cerebro" and memory.inbox_folder() == "06-Inbox"
    assert len(memory.areas()) == 7 and "01-Perfil/contexto-definitivo.md" in [d.relative_path for d in memory.documents()]
    (root / "00-Inicio.md").write_text("meu", encoding="utf-8")
    with pytest.raises(FileExistsError):
        create_brain(tmp_path, date(2026, 12, 23))
    assert (root / "00-Inicio.md").read_text(encoding="utf-8") == "meu"


def test_the_first_use_offers_to_create_one(tmp_path, monkeypatch):
    from pluribus.desktop import app as desktop
    from pluribus.settings import UserSettings
    b = Bench(tmp_path)
    b.window.close()
    b.store.save(UserSettings())
    w = b.window = b.open()
    (tmp_path / "Documentos").mkdir()
    monkeypatch.setattr(desktop, "documents_folder", lambda: tmp_path / "Documentos")
    b.item(w.home, "chooseMemoryButton")
    b.click(w.home, "newBrainButton")
    assert (tmp_path / "Documentos/Cerebro/00-Inicio.md").is_file() and "Cérebro criado" in w.toast.label.text()
    assert b.store.load().settings.memory_path == str(tmp_path / "Documentos" / "Cerebro")
    w._create_brain()
    assert "Já existe" in w.toast.label.text()
    w.close()


# ----- the manual -----

def test_the_manual_is_whole_and_says_what_the_app_has(tmp_path):
    text = connections.MANUAL.read_text(encoding="utf-8")
    folder = connections.MANUAL.parent
    pictures = re.findall(r'<img[^>]+src="([^"]+)"', text)
    assert pictures and all((folder / name).is_file() for name in pictures) and text.count("alt=") == len(pictures)
    ids = set(re.findall(r'id="([^"]+)"', text))
    assert all(target in ids for target in re.findall(r'href="#([^"]+)"', text))
    for _, command, run in connections.INSTALL.values():
        assert command.replace("|", "|") in text.replace("&quot;", '"') and run in text
    from pluribus.assistant.intents import parse
    phrases = re.findall(r'<q class="fala">([^<]+)</q>', text)
    assert len(phrases) > 12 and [phrase for phrase in phrases if parse(phrase) is None] == []       # every phrase really works
    b = Bench(tmp_path)
    w = b.window
    shown = {w.connections_box.test_button.text(), w.connections_box.copy_button.text(), "Usar chave de API…",
             "Criar pasta Cérebro", "Ligar as IAs…", "Já tenho uma pasta", "Entregar imagem", "Ver rodando", "Salvar no cérebro"}
    assert [name for name in shown if name not in text] == []
    assert sys.platform and "Ultron" not in text
    w.close()
