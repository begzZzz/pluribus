"""1.0: a request stops for the user's data, not for the prices and contacts an IA made up."""
from tests.fakes_ai import ADJUST, APPROVE, delivery, plan, pump
from tests.test_automatic_demands import Bench

MENU = "Café R$ 8,00\nBolo R$ 12,00\ncontato@exemplo.com (11) 3333-4444"


def _bench(tmp_path, votes=(ADJUST, APPROVE)):
    votes = iter(votes)

    def answer(command, prompt):
        if "Você é o CEO" in prompt:
            return plan([("e1", "claude", "Escreva", [], [])], ["chatgpt"])
        return next(votes, APPROVE) if "Rodada de discussão" in prompt else delivery(MENU)
    return Bench(tmp_path, answer)


def test_made_up_prices_and_contacts_do_not_stop(tmp_path):
    b = _bench(tmp_path)
    b.run("um site de cafeteria")
    assert b.s["stage"] == "final" and "R$ 8,00" in b.s["final"]["artifact"]


def test_what_the_user_wrote_is_shown_and_asked_only_once(tmp_path):
    b = _bench(tmp_path)
    b.run("um site; meu telefone é (11) 99999-1234")
    assert b.s["stage"] == "package" and b.ai.asked == []
    assert b.s["package"]["findings"] == [{"kind": "telefone", "value": "(11) 99999-1234"}]
    b.bridge.approveAndSend(True)
    pump(200)
    assert b.s["stage"] == "final"                          # plan, step, two rounds: not asked again
    b.bridge.reopenDiscussion("cobre R$ 99,00")             # something new of the user
    pump(100)
    assert b.s["stage"] == "package" and b.s["package"]["findings"] == [{"kind": "valor em reais", "value": "R$ 99,00"}]
    b.bridge.approveAndSend(True)
    pump(200)
    assert b.s["stage"] == "final"


def test_what_the_user_adds_by_editing_is_asked(tmp_path):
    b = _bench(tmp_path, (APPROVE,))
    b.run("um site")
    b.bridge.editFinal(MENU + "\nCPF 529.982.247-25")
    b.bridge.reopenDiscussion("")
    pump(100)
    assert b.s["stage"] == "package" and [f["kind"] for f in b.s["package"]["findings"]] == ["CPF"]


def test_a_demand_stopped_by_an_older_version_goes_on(tmp_path):
    b = _bench(tmp_path)
    b.ai.hold = True
    b.bridge.startAutomatic("um site de cafeteria")
    for _ in range(2):
        pump(5)
        b.ai.turns[-1].finish()
    pump(5)
    from dataclasses import replace
    from pluribus.orchestration.sensitive import find_sensitive
    session, current = b.bridge.session, b.bridge._current_id
    b.bridge._stop_request()
    package = session.package(current)
    assert package.round_number == 1
    session._packages[current] = replace(package, findings=find_sensitive(package.text), approved=False, released=False)
    b.bridge._store_now() if hasattr(b.bridge, "_store_now") else b.bridge._rebuild()
    b.ai.hold = False
    other = b.new_bridge()
    other.openDemand(b.bridge.demand_id)
    assert not other.session.package(current).findings
    other.resumeAutomatic()
    pump(200)
    assert other.state["stage"] == "final"
    other.close()
