"""0.8b: the demand as blocks and arrows (read-only view of a DemandSession)."""

import json

from pluribus.orchestration import Phase
from pluribus.orchestration.canvas import (
    CEO_ID, DELIVERY_ID, DEMAND_ID, DISCUSSION_ID, STATE_LABELS, NodeKind, NodeState, build_canvas,
)
from test_orchestration_session import executed, planned, send, session, vote


def edges(graph):
    return {(edge.source, edge.target) for edge in graph.edges}


def test_new_demand_shows_demand_and_ceo_ready():
    s = session()
    graph = build_canvas(s)
    assert [node.node_id for node in graph.nodes] == [DEMAND_ID, CEO_ID]
    assert graph.node(CEO_ID).state is NodeState.READY
    assert graph.node(CEO_ID).title == "CEO · ChatGPT"
    assert edges(graph) == {(DEMAND_ID, CEO_ID)}
    assert graph.phase is Phase.PLANNING


def test_plan_request_goes_through_approval_release_and_taken():
    s = session()
    package = s.request_plan()
    assert build_canvas(s).node(CEO_ID).state is NodeState.NEEDS_APPROVAL
    assert build_canvas(s).node(CEO_ID).package_id == package.package_id
    s.approve(package.package_id)
    assert build_canvas(s).node(CEO_ID).state is NodeState.APPROVED
    s.release(package.package_id)
    assert build_canvas(s).node(CEO_ID).state is NodeState.RELEASED
    assert build_canvas(s, taken=[package.package_id]).node(CEO_ID).state is NodeState.TAKEN


def test_sensitive_request_is_flagged():
    s = session()
    s.demand = "CPF 123.456.789-09 do cliente"  # the CEO request carries the demand
    s._own(s.demand)
    graph = build_canvas(s)
    s.request_plan()
    node = build_canvas(s).node(CEO_ID)
    assert graph.node(CEO_ID).state is NodeState.READY
    assert node.state is NodeState.SENSITIVE


def test_failed_plan_is_explained_on_the_ceo_block():
    s = session()
    package = s.request_plan()
    s.submit_plan(*send(s, package, "sem plano nenhum"))
    s.request_plan()
    node = build_canvas(s).node(CEO_ID)
    assert node.state is NodeState.NEEDS_APPROVAL
    assert "erro" in node.detail


def test_plan_lays_out_steps_by_dependency():
    s = planned(session())
    graph = build_canvas(s)
    e1, e2, e3 = (graph.node(f"etapa:{step}") for step in ("e1", "e2", "e3"))
    assert (e1.column, e2.column, e3.column) == (2, 3, 4)
    assert graph.node(DISCUSSION_ID).column == 5 and graph.node(DELIVERY_ID).column == 6
    assert e2.kind is NodeKind.STEP and e2.subtitle == "Revisão" and e2.title == "e2 · Claude"
    assert e2.pending_files == 1 and e1.files == 1
    assert edges(graph) >= {(CEO_ID, "etapa:e1"), ("etapa:e1", "etapa:e2"), ("etapa:e1", "etapa:e3"),
                            ("etapa:e2", "etapa:e3"), ("etapa:e3", DISCUSSION_ID), (DISCUSSION_ID, DELIVERY_ID)}
    assert ("etapa:e1", DISCUSSION_ID) not in edges(graph)  # e1 feeds other steps, not the discussion directly
    assert graph.node(CEO_ID).state is NodeState.DONE
    assert all(graph.node(f"etapa:{step}").state is NodeState.WAITING for step in ("e1", "e2", "e3"))


def test_parallel_steps_share_a_column_and_get_rows():
    s = session()
    package = s.request_plan()
    plan = {"pluribus_plano": 1, "resumo": "Paralelo", "revisores": ["claude"], "etapa_final": "e3", "etapas": [
        {"id": "e1", "ia": "gemini", "tarefa": "A", "usa": []},
        {"id": "e2", "ia": "claude", "tarefa": "B", "usa": []},
        {"id": "e3", "ia": "chatgpt", "tarefa": "C", "usa": ["e1", "e2"]}]}
    s.submit_plan(*send(s, package, "```json\n" + json.dumps(plan) + "\n```"))
    graph = build_canvas(s)
    e1, e2, e3 = (graph.node(f"etapa:{step}") for step in ("e1", "e2", "e3"))
    assert e1.column == e2.column == 2 and {e1.row, e2.row} == {0.0, 1.0}
    assert e3.column == 3
    assert graph.node(DEMAND_ID).row == graph.node(DISCUSSION_ID).row == 0.5  # centred on the tallest column


def test_execution_states_follow_the_packages():
    s = planned(session())
    s.confirm_file("e2", "Estilo/guia.md")
    s.start_execution()
    graph = build_canvas(s)
    assert graph.node("etapa:e1").state is NodeState.READY
    assert graph.node("etapa:e2").state is NodeState.WAITING
    package = s.step_package("e1")
    assert build_canvas(s).node("etapa:e1").state is NodeState.NEEDS_APPROVAL
    s.submit_step(*send(s, package, "resultado e1"))
    graph = build_canvas(s)
    assert graph.node("etapa:e1").state is NodeState.WARNING  # plain text instead of the agreed answer block
    assert graph.node("etapa:e2").state is NodeState.READY


def test_discussion_counts_votes_and_ends_in_consensus():
    s = executed(session())
    graph = build_canvas(s)
    assert graph.phase is Phase.DISCUSSION
    assert graph.node(DISCUSSION_ID).state is NodeState.READY
    assert graph.node(DISCUSSION_ID).subtitle == "Rodada 1 · 0 de 3 votos"
    packages = s.review_packages()
    assert build_canvas(s).node(DISCUSSION_ID).state is NodeState.NEEDS_APPROVAL
    s.submit_review(*send(s, packages[0], vote("aprovar")))
    assert build_canvas(s).node(DISCUSSION_ID).subtitle == "Rodada 1 · 1 de 3 votos"
    for package in packages[1:]:
        s.submit_review(*send(s, package, vote("aprovar")))
    graph = build_canvas(s)
    assert graph.node(DISCUSSION_ID).state is NodeState.DONE
    assert graph.node(DELIVERY_ID).state is NodeState.DONE
    assert graph.node(DELIVERY_ID).subtitle == "Feita por Muse"


def test_revision_and_closing_by_the_user():
    s = executed(session())
    packages = s.review_packages()
    for package in packages:  # 2/3 approvals would already be consensus
        s.submit_review(*send(s, package, vote("ajustar", "Mais curto")))
    assert s.phase is Phase.REVISION
    node = build_canvas(s).node(DISCUSSION_ID)
    assert node.state is NodeState.READY and node.subtitle == "Ajustes depois da rodada 1"
    s.revision_package()
    assert build_canvas(s).node(DISCUSSION_ID).state is NodeState.NEEDS_APPROVAL
    s.close_by_user()
    graph = build_canvas(s)
    assert graph.node(DISCUSSION_ID).subtitle == "Você aprovou a versão"
    assert graph.node(DELIVERY_ID).state is NodeState.DONE


def test_no_consensus_is_a_warning():
    s = executed(session(max_rounds=1))
    packages = s.review_packages()
    for package in packages:
        s.submit_review(*send(s, package, vote("ajustar", "Refazer")))
    graph = build_canvas(s)
    assert graph.phase is Phase.NO_CONSENSUS
    assert graph.node(DISCUSSION_ID).state is NodeState.WARNING
    assert graph.node(DELIVERY_ID).state is NodeState.WARNING


def test_canvas_never_changes_the_session_and_exports_plain_data():
    s = planned(session())
    before = (s.phase, len(s.packages()), len(s.board))
    data = build_canvas(s).to_dict()
    assert (s.phase, len(s.packages()), len(s.board)) == before
    json.dumps(data)  # plain data only
    assert {node["stateLabel"] for node in data["nodes"]} <= set(STATE_LABELS.values())
    assert all(set(edge) == {"from", "to"} for edge in data["edges"])
    ids = {node["id"] for node in data["nodes"]}
    assert all(edge["from"] in ids and edge["to"] in ids for edge in data["edges"])


def test_every_state_has_a_text_label():
    assert set(STATE_LABELS) == set(NodeState)
