"""1.0: demands that run by themselves, survive failures and closing the app, and keep a history."""
import zipfile
from datetime import datetime

import pytest

from pluribus.desktop.attachments import AttachmentError, read_attachment
from pluribus.desktop.flow import FlowBridge, FlowContext
from pluribus.orchestration import AreaLevel
from pluribus.orchestration.history import DemandStore, HistoryError
from tests.fakes_ai import ADJUST, APPROVE, FakeAi, app, delivery, plan, pump
from tests.test_flow_screen import TEAM, _memory

TWO = [("e1", "chatgpt", "Escreva", ["Projetos/post.md"], []), ("e2", "claude", "Revise", [], ["e1"])]


def standard(command, prompt):
    if "Você é o CEO" in prompt:
        return plan(TWO, ["gemini"])
    if "Rodada de discussão" in prompt:
        return APPROVE
    return delivery(f"feito por {command}")


class Bench:
    def __init__(self, tmp_path, answer=standard, installed=("claude", "codex", "agy"), files=()):
        self.ai = FakeAi(answer, installed)
        (tmp_path / "mem").mkdir(exist_ok=True)
        self.memory = _memory(tmp_path / "mem")
        self.store = DemandStore(tmp_path / "demandas")
        self.kept, self.files = [], list(files)
        self.bridge = self.new_bridge()

    def new_bridge(self):
        return FlowBridge(FlowContext(
            memory=lambda: self.memory,
            area_levels=lambda: {"Projetos": AreaLevel.FREE, "Estilo": AreaLevel.CONFIRM},
            team=lambda: TEAM, saved_ceo=lambda: "claude", save_ceo=lambda pid: None,
            open_app=lambda pid: (True, "App aberto."), ai=self.ai.service, store=self.store,
            clock=lambda: datetime(2026, 12, 23, 10), choose_files=lambda: self.files,
            keep=lambda text, origin: self.kept.append((text, origin))), app().clipboard())

    @property
    def s(self):
        return self.bridge.state

    def run(self, text="Fazer um post"):
        self.bridge.startAutomatic(text)
        pump()


def commands(bench):
    return [command for command, _ in bench.ai.asked]


def test_a_demand_goes_from_request_to_delivery_without_the_user(tmp_path):
    bench = Bench(tmp_path)
    bench.run()
    assert bench.s["stage"] == "final" and bench.s["final"]["consensus"]
    assert bench.s["final"]["artifact"] == "feito por claude"
    assert commands(bench) == ["claude", "codex", "claude", "agy"]
    assert "organização" in bench.ai.asked[1][1]          # the free file went to the step that needs it
    assert "Parecer sigiloso" not in str(bench.ai.asked) and "parecer.md" not in str(bench.ai.asked)
    assert "- muse: Muse" in bench.ai.asked[0][1] and "leva o pedido ao app" in bench.ai.asked[0][1]
    bench.bridge.keepFinal()
    assert bench.kept == [("# Fazer um post\n\nfeito por claude", "demanda feita por ChatGPT e Claude")]


def test_history_keeps_the_demand_and_opens_it_again(tmp_path):
    bench = Bench(tmp_path)
    bench.run("Primeira")
    bench.bridge.reset()
    item = bench.s["history"][0]
    assert item["title"] == "Primeira" and item["finished"] and item["ias"] == "Claude, ChatGPT, Gemini"
    other = bench.new_bridge()
    other.openDemand(item["id"])
    assert other.state["stage"] == "final" and other.state["final"]["artifact"] == "feito por claude"
    assert len(other.state["board"]) == 4 and other.state["demand"] == "Primeira"
    other.reset()
    other.removeDemand(item["id"])
    assert other.state["history"] == [] and (tmp_path / "demandas/removidas" / item["id"]).is_dir()


def test_failure_is_tried_again_then_another_ia_takes_over(tmp_path):
    def answer(command, prompt):
        if command == "codex":
            raise RuntimeError("limite do plano")
        return standard(command, prompt)
    bench = Bench(tmp_path, answer)
    bench.run()
    assert bench.s["stage"] == "final"
    assert commands(bench).count("codex") == 2
    assert bench.bridge.session.plan.steps[0].platform_id in ("gemini", "claude")
    assert bench.ai.service.state("chatgpt") == ("failed", "limite do plano")


def test_when_nobody_can_answer_it_stops_and_says_why(tmp_path):
    def answer(command, prompt):
        raise RuntimeError("faça login")
    bench = Bench(tmp_path, answer, installed=("claude",))
    bench.run()
    assert bench.s["stage"] == "package" and "faça login" in bench.s["paused"]
    bench.ai.answer = lambda command, prompt: (
        plan([("e1", "claude", "Faça", [], [])], ["claude"]) if "Você é o CEO" in prompt else standard(command, prompt))
    bench.bridge.resumeAutomatic()      # after signing in
    pump()
    assert bench.s["paused"] == "" and bench.s["stage"] == "final"


def test_unreadable_plan_is_asked_again_and_then_the_ceo_changes(tmp_path):
    def answer(command, prompt):
        if "Você é o CEO" in prompt and command == "claude":
            return "não sei fazer JSON"
        return standard(command, prompt)
    bench = Bench(tmp_path, answer)
    bench.run()
    assert bench.s["stage"] == "final" and bench.s["ceo"] == "ChatGPT"
    assert commands(bench)[:3] == ["claude", "claude", "codex"]


def test_reviewer_that_never_votes_is_replaced_or_leaves(tmp_path):
    def answer(command, prompt):
        if "Rodada de discussão" in prompt and command == "agy":
            return "gostei"
        return standard(command, prompt)
    bench = Bench(tmp_path, answer)
    bench.run()
    assert bench.s["stage"] == "final" and bench.s["final"]["consensus"]
    assert bench.bridge.session.plan.reviewers == ("chatgpt",) or bench.bridge.session.plan.reviewers == ("claude",)


def test_adjustments_make_a_new_version(tmp_path):
    votes = iter([ADJUST, APPROVE])

    def answer(command, prompt):
        return next(votes) if "Rodada de discussão" in prompt else standard(command, prompt)
    bench = Bench(tmp_path, answer)
    bench.run()
    assert bench.s["final"]["consensus"] and bench.s["final"]["rounds"] == 2


def test_confirm_files_and_sensitive_data_wait_for_the_user(tmp_path):
    def answer(command, prompt):
        if "Você é o CEO" in prompt:
            return plan([("e1", "claude", "Escreva", ["Estilo/guia.md"], [])], ["gemini"])
        return standard(command, prompt)
    bench = Bench(tmp_path, answer)
    bench.run()
    assert bench.s["stage"] == "plan" and len(bench.ai.asked) == 1
    bench.bridge.confirmFile("e1", "Estilo/guia.md")
    bench.bridge.startExecution()
    pump()
    assert bench.s["stage"] == "final" and "Tom direto" in bench.ai.asked[1][1]

    bench.bridge.reset()
    bench.ai.asked.clear()
    bench.run("Escreva para fulano@exemplo.com")
    assert bench.s["stage"] == "package" and bench.ai.asked == []
    bench.bridge.approveAndSend(False)
    assert bench.ai.asked == [] and bench.s["error"]
    bench.bridge.approveAndSend(True)
    pump()
    assert len(bench.ai.asked) == 1            # the plan went; the next request has the data again
    assert bench.s["stage"] == "plan"


def test_pause_close_and_continue_after_reopening(tmp_path):
    bench = Bench(tmp_path)
    bench.ai.hold = True
    bench.run()
    assert bench.s["stage"] == "running" and bench.bridge.working
    demand_id = bench.bridge._demand_id
    bench.bridge.close()                       # the app closes in the middle
    assert bench.ai.stopped == 1
    bench.ai.hold = False
    again = bench.new_bridge()
    assert not again.state["history"][0]["finished"]
    again.openDemand(demand_id)
    assert again.state["stage"] == "package" and again.state["paused"]
    again.resumeAutomatic()
    pump()
    assert again.state["stage"] == "final"


def test_late_answer_of_a_stopped_request_is_ignored(tmp_path):
    bench = Bench(tmp_path)
    bench.bridge.startAutomatic("x")
    bench.bridge.pauseAutomatic()
    pump()
    assert bench.s["stage"] == "package" and bench.s["paused"] and not bench.bridge.session.board


def test_without_programs_automatic_is_not_offered(tmp_path):
    bench = Bench(tmp_path, installed=())
    assert not bench.s["canAutomate"]
    bench.run()
    assert bench.s["stage"] == "start" and bench.s["error"]


def test_images_and_every_field_survive_the_disk(tmp_path):
    bench = Bench(tmp_path)
    bench.run()
    session = bench.bridge.session
    session.attach_image(b"\x89PNG\r\n\x1a\nabc")
    bench.bridge.refresh()
    loaded = bench.store.load(bench.bridge._demand_id, bench.memory.read)
    assert loaded.final() == session.final() and loaded.plan == session.plan and loaded.votes() == session.votes()
    with pytest.raises(HistoryError):
        bench.store.load("../../x", bench.memory.read)
    (tmp_path / "demandas" / bench.bridge._demand_id / "demanda.json").write_text("{", encoding="utf-8")
    assert bench.store.list() == ()


def test_attachments_go_with_the_demand(tmp_path):
    (tmp_path / "dados.csv").write_text("a;b\n1;2", encoding="utf-8")
    (tmp_path / "foto.png").write_bytes(b"x")
    with zipfile.ZipFile(tmp_path / "t.docx", "w") as z:
        z.writestr("word/document.xml", "<w:p><w:t>Olá &amp; tchau</w:t></w:p><w:p><w:t>fim</w:t></w:p>")
    assert read_attachment(tmp_path / "t.docx")[1] == "Olá & tchau\nfim"
    with pytest.raises(AttachmentError):
        read_attachment(tmp_path / "foto.png")
    bench = Bench(tmp_path, files=[tmp_path / "dados.csv", tmp_path / "foto.png"])
    bench.bridge.attachFiles()
    assert bench.s["attachments"] == ["dados.csv"] and ".png" in bench.s["error"]
    bench.run()
    assert "1;2" in bench.ai.asked[0][1] and bench.s["attachments"] == []


# ----- Muse has no command line here: the user carries its part --------------------------------------

def _with_muse(steps, reviewers):
    def answer(command, prompt):
        return plan(steps, reviewers) if "Você é o CEO" in prompt else standard(command, prompt)
    return answer


def test_muse_takes_part_and_only_its_request_needs_the_user(tmp_path):
    steps = [("e1", "muse", "Versão para redes", [], []), ("e2", "chatgpt", "Escreva", [], []),
             ("e3", "claude", "Junte", [], ["e1", "e2"])]
    bench = Bench(tmp_path, _with_muse(steps, ["gemini"]))
    bench.run()
    assert commands(bench) == ["claude", "codex"]                 # what does not depend on the user goes first
    assert bench.s["stage"] == "package" and bench.s["package"]["ia"] == "Muse" and bench.s["byHand"]
    assert bench.s["canPassOn"] and "Sua vez" in bench.s["notice"] and "app do Muse" in bench.bridge.summary()["status"]
    # Closing the app here loses nothing.
    demand = bench.bridge._demand_id
    bench.bridge.reset()
    bench.bridge = bench.new_bridge()
    bench.bridge.openDemand(demand)
    bench.bridge.resumeAutomatic()
    assert bench.s["package"]["ia"] == "Muse" and bench.s["byHand"]
    bench.bridge.approveAndSend(False)
    assert bench.s["stage"] == "waiting" and app().clipboard().text().startswith("Você faz parte")
    bench.bridge.submitManual(delivery("texto do Muse"))
    pump()
    assert bench.s["stage"] == "final" and bench.s["final"]["consensus"]
    assert commands(bench) == ["claude", "codex", "claude", "agy"] and "texto do Muse" in bench.ai.asked[2][1]


def test_the_user_can_pass_the_part_of_muse_on_or_leave_it_out(tmp_path):
    bench = Bench(tmp_path, _with_muse([("e1", "muse", "Escreva", [], [])], ["gemini", "muse"]))
    bench.run()
    assert bench.s["package"]["ia"] == "Muse"
    bench.bridge.passOn()
    pump()
    assert bench.s["package"]["ia"] == "Muse" and bench.s["package"]["title"].startswith("Discussão")
    bench.bridge.approveAndSend(False)                            # even after copying it
    bench.bridge.passOn()
    pump()
    assert bench.s["stage"] == "final" and "muse" not in commands(bench)

    bench.bridge.reset()
    bench.bridge.toggleByHand("muse")
    assert bench.s["byHandTeam"] == [{"id": "muse", "name": "Muse", "chosen": False}]
    bench.ai.answer = standard
    bench.run()
    assert "muse" not in bench.ai.asked[-4][1].lower() and bench.s["stage"] == "final"


def test_the_screen_shows_that_a_long_step_goes_on(tmp_path, monkeypatch):
    import pluribus.desktop.flow as flow
    now = [100.0]
    monkeypatch.setattr(flow.time, "monotonic", lambda: now[0])
    bench = Bench(tmp_path)
    bench.ai.hold = True
    bench.run()
    assert bench.bridge.progress["status"] == "Trabalhando há 0 s" and bench.ai.runners[-1].live
    now[0] += 200
    bench.ai.turns[-1].piece.emit('```json\n{"entrega": "Linha 1\\nLinha \\"2')
    progress = bench.bridge.progress
    assert progress["status"].startswith("Escrevendo · ") and progress["status"].endswith("3 min 20 s")
    assert progress["text"] == 'Linha 1\nLinha "2' and progress["slow"]
    bench.bridge.pauseAutomatic()
    assert bench.bridge.progress["status"] == "" and not bench.bridge._clock.isActive()


def test_the_ceo_is_told_what_the_team_cannot_do(tmp_path):
    bench = Bench(tmp_path)
    bench.run()
    assert "não altera o Pluribus" in bench.ai.asked[0][1] and "Não peça sistemas inteiros" in bench.ai.asked[0][1]
