"""What a demand spent in tokens (1.0), as each IA's own program reported it, and how to spend less.

Nothing here is estimated: an answer whose program told nothing counts as "not informed". `read` is all
that the IA read, `cached` is the part of it the service had already seen, `written` includes thinking.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pluribus.orchestration.plan import extract_json_object

ADVICE = "dica"             # the question about saving: shown apart, it is not part of the demand
MAX_DEMAND_CHARS = 3_000


@dataclass(frozen=True)
class Spent:
    package_id: str
    purpose: str
    platform_id: str
    step_id: str | None = None
    round_number: int = 0
    read: int | None = None         # None: the program did not say
    cached: int = 0
    written: int = 0
    sent_chars: int = 0             # size of the text Pluribus sent
    image: bool = False             # made an image: counted apart, the program does not say its cost
    failed: bool = False

    @property
    def total(self) -> int:
        return (self.read or 0) + self.written


@dataclass(frozen=True)
class Account:
    """The sum of a demand."""
    total: int = 0
    read: int = 0
    cached: int = 0
    written: int = 0
    images: int = 0
    wasted: int = 0                 # in answers that failed or came out of the format
    unknown: int = 0                # answers without a number
    by_ia: tuple[tuple[str, int], ...] = field(default=())


def account(entries: tuple[Spent, ...] | list[Spent]) -> Account | None:
    """None when there is nothing measured."""
    entries = [entry for entry in entries if entry.purpose != ADVICE]
    known = [entry for entry in entries if entry.read is not None]
    if not known:
        return None
    by_ia: dict[str, int] = {}
    for entry in known:
        by_ia[entry.platform_id] = by_ia.get(entry.platform_id, 0) + entry.total
    return Account(sum(e.total for e in known), sum(e.read for e in known), sum(e.cached for e in known),
                   sum(e.written for e in known), sum(e.image and not e.failed for e in entries),
                   sum(e.total for e in known if e.failed), len(entries) - len(known),
                   tuple(sorted(by_ia.items(), key=lambda item: -item[1])))


def tokens(number: int) -> str:
    """850 · 84,2 mil · 1,3 milhão"""
    if number < 1_000:
        return str(number)
    if number < 999_950:
        return f"{number / 1_000:.1f}".replace(".", ",").removesuffix(",0") + " mil"
    text = f"{number / 1_000_000:.1f}".replace(".", ",").removesuffix(",0")
    return f"{text} {'milhão' if number < 2_000_000 else 'milhões'}"


def advice_prompt(demand: str, team: dict[str, str], rows: list[tuple[str, Spent]], total: Account, rounds: int) -> str:
    """For the CEO. Only sizes go, never the delivery nor the memory files: asking must cost little."""
    demand = demand.strip()
    if len(demand) > MAX_DEMAND_CHARS:
        demand = demand[:MAX_DEMAND_CHARS].rstrip() + "… (cortada aqui)"
    lines = []
    for label, entry in rows:
        if entry.purpose == ADVICE:
            continue
        spent = "gasto não informado" if entry.read is None else \
            f"leu {entry.read} (reaproveitados {entry.cached}), escreveu {entry.written}"
        marks = ", gerou imagem" * entry.image + ", resposta perdida" * entry.failed
        lines.append(f"- {label}, {team.get(entry.platform_id, entry.platform_id)}: {spent}; "
                     f"texto enviado: {entry.sent_chars} caracteres{marks}")
    return "\n".join([
        "Você foi o CEO de uma demanda que o time de IAs do Pluribus acabou de concluir. O usuário quer saber se dá para "
        "gastar menos tokens na próxima vez, sem piorar a entrega.",
        "", "A DEMANDA", f"<<<\n{demand}\n>>>",
        "", f"O GASTO, EM TOKENS ({total.total} no total, {rounds} rodada(s) de discussão)", *lines,
        "", "COMO LER",
        "- Cada pedido é uma conversa nova: o que a etapa precisa é reenviado.",
        "- Em português, 1 token tem cerca de 3 a 4 caracteres. O que foi lido muito além do texto enviado são instruções do "
        "próprio programa da IA e imagens anexas: ninguém as reduz escrevendo menos, só fazendo menos pedidos.",
        "- Reaproveitados são tokens que o serviço já tinha lido; costumam pesar menos no limite do plano.",
        "", "O QUE O USUÁRIO PODE MUDAR",
        "- O texto da demanda: tamanho e formato da entrega, o que fica de fora, quantas etapas e revisores, se quer imagem.",
        "- Os anexos e quais áreas do cérebro ficam livres.",
        "- Usar o assistente do Início, que é uma pergunta só, em vez de uma demanda, quando não precisa de time.",
        "", "RESPONDA",
        "Diga primeiro se vale a pena otimizar: se o gasto já foi razoável, diga isso e pare aí. Senão, dê até quatro dicas, "
        "da que mais economiza para a que menos, cada uma ligada a um número acima. Economia futura é estimativa: diga "
        "\"cerca de\". Não invente recursos que não estão nesta lista. Português simples, sem marcação, até 1200 caracteres. "
        "Em \"pedido\", escreva a demanda de novo, pronta para usar e mais econômica, ou deixe vazio se não houver o que mudar.",
        "```json", '{"analise": "...", "pedido": "..."}', "```"])


def parse_advice(answer: str) -> tuple[str, str]:
    """(analysis, leaner request or "")."""
    raw = extract_json_object(answer, "analise")
    if raw is None or type(raw.get("analise")) is not str or not raw["analise"].strip():
        return answer.strip(), ""
    lean = raw.get("pedido")
    return raw["analise"].strip(), lean.strip() if type(lean) is str else ""
