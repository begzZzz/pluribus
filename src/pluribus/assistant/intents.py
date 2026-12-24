"""Commands the assistant carries out by itself, at once, without asking any IA.

Same idea as Open Ultron's instant commands (Apache-2.0), rewritten for Portuguese. The
patterns match whole requests: anything with more to it goes to an IA. Every command here
is internal and reversible; none sends, publishes, deletes or runs programs with arguments.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum


class Action(str, Enum):
    TIME = "hora"
    DATE = "data"
    STOP = "parar"
    NEW_CHAT = "nova_conversa"
    OPEN_APP = "abrir_app"
    OPEN_PAGE = "abrir_tela"
    NEW_DEMAND = "criar_demanda"
    DEMAND_STATUS = "status_demanda"
    KEEP = "salvar_no_cerebro"
    SEARCH = "buscar_no_cerebro"
    INBOX = "ver_inbox"
    HELP = "ajuda"
    NEW_IMAGE = "gerar_imagem"
    ASK_IA = "perguntar_a_uma_ia"          # argument: the platform
    RUN_SITE = "ver_site"
    READ_DELIVERY = "ler_entrega"
    OPEN_DELIVERY = "abrir_entrega"
    KEEP_DELIVERY = "salvar_entrega"
    PAUSE_DEMAND = "pausar_demanda"
    RESUME_DEMAND = "continuar_demanda"
    SKIP_IMAGE = "seguir_sem_imagem"
    OPTIMIZE = "otimizar_gasto"
    USAGE = "ver_gasto"
    WHO = "quem_e_voce"
    DAY = "resumo_do_dia"
    TEACH = "atualizar_ias"


@dataclass(frozen=True)
class Command:
    action: Action
    argument: str = ""


APPS = {"chatgpt": "chatgpt", "chat gpt": "chatgpt", "gemini": "gemini", "claude": "claude", "cloud": "claude",
        "muse": "muse", "meta": "muse"}
PAGES = {"inicio": "home", "início": "home", "demandas": "flow", "as demandas": "flow", "canvas": "integrate",
         "integrar ias": "integrate", "terminais": "integrate",
         "inteligências": "intelligences", "inteligencias": "intelligences", "cérebro": "memory", "cerebro": "memory",
         "memória": "memory", "memoria": "memory", "configurações": "settings", "configuracoes": "settings",
         "configuração": "settings"}

_CALL = r"^\s*(?:(?:ei|oi|ol[aá]|ok|hey)[\s,]+)?(?:pl[uú]ribus%s)\b[\s,.:!?]*"     # + the name the user gave
_PLEASE = re.compile(r"[\s,]*(?:por favor|por gentileza|pfv|pf)[\s.!]*$|^\s*por favor[\s,]+", re.I)
_MAKE = r"(?:(?:me |voc[eê] pode |pode |quero que voc[eê] )?(?:cri[ae]r?|crie|fa[cç]a|fazer|faz|mont[ae]r?|monte|desenvolv[ae]r?|ger[ae]r?|gere|desenh[ae]r?|desenhe))"
_PICTURE = r"(?:uma?|outra|outro) (?:nova? )?(?:imagem|foto(?:grafia)?|ilustra[cç][aã]o|logo(?:tipo|marca)?|desenho)"
_DELIVERY = r"(?:a |o )?(?:entrega|resultado(?: final)?|resultado da demanda|entrega da demanda)"
_SHOW = r"(?:abr[aei]r?|abre|mostr[ae]r?|mostre|ver|veja|quero ver|me mostr[ae]|me mostre)"
_ASK = re.compile(r"^(?:pergunt[ae]r?|pergunte|pe[cç]a|pede|pedir|consult[ae]r?|consulte)[\s,]+(?:ao?|pr[oa]|para [oa])\s+"
                  r"(chat ?gpt|codex|gemini|agy|claude|cloud|muse|meta)\b[\s,:]*(?P<rest>.+)$", re.I | re.S)
_OPEN = r"(?:abr[aei]r?|abre|mostr[ae]r?|v[aá] para|ir para)"
_ARTICLE = r"(?:o |a |os |as |no |na |meu |minha )?"
_RULES: tuple[tuple[re.Pattern, Action], ...] = tuple((re.compile(rf"^(?:{pattern})[\s.!?]*$", re.I | re.S), action)
    for pattern, action in (
        (r"(?:pare|para|parar|chega|sil[eê]ncio|obrigad[oa]|s[oó] isso|era s[oó] isso|pode parar|tchau)", Action.STOP),
        (r"(?:que horas? (?:s[aã]o|[eé])(?: agora)?|(?:me )?(?:diz|diga|fala) as? horas?|horas)", Action.TIME),
        (r"(?:que dia [eé] hoje|qual (?:[eé] )?a data(?: de hoje)?|data de hoje)", Action.DATE),
        (r"(?:quem [eé] voc[eê]|(?:qual (?:[eé] )?(?:o )?)?(?:o )?seu nome|como (?:voc[eê] se chama|(?:eu )?(?:te|posso te) chamo|posso te chamar))", Action.WHO),
        (r"(?:nova conversa|come[cç]ar? (?:uma )?(?:nova|outra) conversa|limpar? (?:a )?conversa)", Action.NEW_CHAT),
        (r"(?:salv[ae]r?|guard[ae]r?|registr[ae]r?)(?: isso| isto| essa resposta| esta resposta| a resposta)? "
         r"(?:no|em) (?:meu )?(?:c[eé]rebro|mem[oó]ria)", Action.KEEP),
        (r"(?:(?:o que|quais) (?:tem|h[aá]|est[aá]o?)(?: as)?(?: pend[eê]ncias)? (?:na|no) (?:minha )?inbox|"
         r"(?:quais (?:s[aã]o )?)?(?:as )?minhas pend[eê]ncias|(?:ver|mostrar?|ler) (?:a )?(?:minha )?inbox)",
         Action.INBOX),
        (r"(?:como (?:est[aá]|vai|anda)|qual (?:[eé] )?o (?:status|andamento) d?)[a ]*(?:minha )?demanda(?: atual)?",
         Action.DEMAND_STATUS),
        (r"(?:ajuda|o que voc[eê] (?:faz|sabe fazer|pode fazer)|quais (?:s[aã]o )?(?:os )?comandos)", Action.HELP),
        (r"(?:busc[ae]r?|busque|procur[ae]r?|procure|pesquis[ae]r?|pesquise)(?: por)? (?P<arg>.+?) "
         r"(?:no|na|em) (?:meu |minha )?(?:c[eé]rebro|mem[oó]ria)", Action.SEARCH),
        (r"(?:busc[ae]r?|busque|procur[ae]r?|procure|pesquis[ae]r?|pesquise) (?:no|na) (?:meu |minha )?"
         r"(?:c[eé]rebro|mem[oó]ria)(?: por| sobre)?[\s:,]+(?P<arg>.+)", Action.SEARCH),
        (r"(?:cri[ae]r?|crie|abr[ae]r?|abre|inici[ae]r?|inicie|nova|fa[cç]a) ?(?:uma )?(?:nova )?demanda"
         r"(?: para| de| sobre)?[\s:,]+(?P<arg>.+)", Action.NEW_DEMAND),
        (r"(?:salv[ae]r?|salve|guard[ae]r?|guarde) " + _DELIVERY + r" (?:no|em) (?:meu )?(?:c[eé]rebro|mem[oó]ria)", Action.KEEP_DELIVERY),
        (r"(?:(?:" + _SHOW + r"|rod[ae]r?|rode) (?:o |a )?(?:site|p[aá]gina)(?: rodando)?|ver rodando)", Action.RUN_SITE),
        (_SHOW + " " + _DELIVERY + r"|" + _SHOW + r" a demanda", Action.OPEN_DELIVERY),
        (r"(?:l[eê]|ler|leia)(?: para mim| pra mim)? " + _DELIVERY + r"(?: para mim| pra mim)?", Action.READ_DELIVERY),
        (r"(?:paus[ae]r?|pause|par[ae]r?|pare|interromp[ae]r?) a demanda", Action.PAUSE_DEMAND),
        (r"(?:continu[ae]r?|continue|retom[ae]r?|retome) a demanda", Action.RESUME_DEMAND),
        (r"(?:sig[ae]|siga|segu[ei]r?|continu[ae]r?|continue|vai) sem (?:a )?imagem", Action.SKIP_IMAGE),
        (r"(?:(?:sim, )?(?:quero saber |gostaria de saber |me diga |me diz )?como (?:posso |d[aá] para |eu )?(?:otimiz[ao]r?|economiz[ao]r?|gastar menos)"
         r"|otimiz[ae]r?|otimize|economiz[ae]r?)(?: (?:o |os |esse |esses |nos |de )?(?:gastos?|tokens?|custos?|consumo)(?: de tokens?)?)?"
         r"(?: d?a demanda)?", Action.OPTIMIZE),
        (r"(?:(?:e )?(?:quanto|quantos tokens?) (?:gastou|custou|foi gasto|foram gastos|consumiu)(?: tokens?)?(?: n?a demanda| com a demanda)?"
         r"|(?:qual (?:foi )?o |ver o |mostr[ae]r? o |mostre o )?gasto(?: de tokens?)?(?: da demanda)?)", Action.USAGE),
        (r"(?:(?:fa[cç]a|faz|fazer|cri[ae]r?|crie|ger[ae]r?|gere|quero) )?(?:o |um |meu )?resumo d[oe] (?:meu )?dia|"
         r"(?:fech[ae]r?|feche|encerr[ae]r?|encerre) o (?:meu )?dia", Action.DAY),
        (r"(?:atualiz[ae]r?|atualize|ensin[ae]r?|ensine) (?:o contexto d)?(?:as |todas as |às )?ias(?: com o resumo(?: do dia)?)?", Action.TEACH),
        # A site is work for the team, and an image is made by whoever makes images: the whole request goes.
        (r"(?P<arg>(?:" + _MAKE + r"|quero|preciso de) " + _PICTURE + r"\b.{3,})", Action.NEW_IMAGE),
        (r"(?P<arg>" + _MAKE + r" (?:uma?|outro|outra) (?:novo |nova )?"
         r"(?:site|landing ?page|p[aá]gina (?:web|de internet|na internet|html)|blog|portf[oó]lio|loja virtual)\b.{3,})", Action.NEW_DEMAND),
    ))


def clean(text: str, name: str = "") -> str:
    """Without the call by name and the courtesy words around the request."""
    call = _CALL % (f"|{re.escape(name)}" if name else "")
    text = re.sub(call, "", text.strip(), count=1, flags=re.I)
    return _PLEASE.sub("", text).strip()


_YES = re.compile(r"^(?:sim|pode|pode sim|sim,? pode|pode (?:criar|fazer|gerar|abrir|come[cç]ar|ir|mandar|mostrar|ler)|manda(?: ver)?|"
                  r"vai(?: em frente)?|isso(?: mesmo)?|claro|confirm[oa]|ok|okay|beleza|quero(?: sim)?|aceito|"
                  r"fa[cç]a(?: isso)?|faz(?: isso)?|bora|com certeza)[\s.!]*$", re.I)
_NO = re.compile(r"^(?:n[aã]o(?: precisa| quero)?|agora n[aã]o|deixa(?: pra l[aá])?|melhor n[aã]o|cancela)[\s.!]*$", re.I)


def yes_or_no(text: str, name: str = "") -> bool | None:
    """The user's answer to something proposed; None when it is another subject."""
    text = clean(text, name)
    return True if _YES.match(text) else False if _NO.match(text) else None


def parse(text: str, name: str = "") -> Command | None:
    """The command, or None when the request is for an IA."""
    text = clean(text, name)
    if not text or len(text) > 4_000:
        return None
    opened = re.match(rf"^{_OPEN}\s+{_ARTICLE}(?:tela (?:de |do |da )?|app (?:do )?|aplicativo (?:do )?)?(.+?)[\s.!?]*$",
                      text, re.I)
    if opened:
        name = opened.group(1).strip().lower()
        if name in APPS:
            return Command(Action.OPEN_APP, APPS[name])
        if name in PAGES:
            return Command(Action.OPEN_PAGE, PAGES[name])
    asked = _ASK.match(text)
    if asked:
        name, rest = " ".join(asked.group(1).lower().split()), asked.group("rest")
        if re.search(r"^(?:que |para |pra )?(?:" + _MAKE + r" )?" + _PICTURE + r"\b", rest, re.I):
            return Command(Action.NEW_IMAGE, text)
        return Command(Action.ASK_IA, {"codex": "chatgpt", "agy": "gemini"}.get(name) or APPS[
            "chatgpt" if name == "chat gpt" else name])
    for pattern, action in _RULES:
        match = pattern.match(text)
        if match:
            argument = (match.groupdict().get("arg") or "").strip().strip("\"'“”")
            return Command(action, argument)
    return None


HELP_TEXT = (
    "Pode falar ou escrever normalmente. Você pede, e eu faço ou passo ao time:\n"
    "• um site: “crie um site para uma loja de sementes”\n"
    "• uma imagem: “gere uma imagem de uma cafeteria ao amanhecer”\n"
    "• qualquer trabalho para o time: “crie uma demanda para…”\n"
    "• acompanhar: “como está a demanda”, “pause a demanda”, “continue a demanda”\n"
    "• a entrega: “mostre o site”, “leia a entrega”, “salve a entrega no cérebro”\n"
    "• o gasto: “quanto gastou a demanda?”, “como otimizar?”\n"
    "• falar com uma IA: “pergunte ao Gemini…”\n"
    "• o cérebro: “procure cardápio sazonal no cérebro”, “salve isso no cérebro”, “ver a Inbox”\n"
    "• o fim do dia: “faça o resumo do dia”, “atualize as IAs”\n"
    "• abrir o ChatGPT, o Gemini, o Claude ou o Muse\n"
    "Quando eu propuser alguma coisa, basta dizer “pode”. O resto vai para a IA mais indicada neste PC."
)
