"""1.0: instant commands, what goes to the IA, speech detection. Pure rules, no screen."""
import math
from array import array
from datetime import datetime

import pytest

from pluribus.assistant.chat import Chat, ChatStore, Message, build_prompt, for_speech, parse_reply
from pluribus.assistant.intents import Action, parse, yes_or_no
from pluribus.assistant.listening import CHUNK_BYTES, Heard, SpeechDetector
from pluribus.memory.retrieval import BrainContext, Passage

NOW = datetime(2026, 12, 23, 10)


@pytest.mark.parametrize("text, action, argument", [
    ("Pluribus, que horas são?", Action.TIME, ""), ("Que dia é hoje", Action.DATE, ""),
    ("abra o ChatGPT", Action.OPEN_APP, "chatgpt"), ("Abrir o app do Gemini, por favor.", Action.OPEN_APP, "gemini"),
    ("abre as configurações", Action.OPEN_PAGE, "settings"), ("mostrar o cérebro", Action.OPEN_PAGE, "memory"),
    ("Crie uma demanda para escrever um post sobre água", Action.NEW_DEMAND, "escrever um post sobre água"),
    ("nova demanda: revisar o texto", Action.NEW_DEMAND, "revisar o texto"),
    ("salve isso no cérebro", Action.KEEP, ""), ("Guarda no meu cérebro!", Action.KEEP, ""),
    ("procure cardápio sazonal no cérebro", Action.SEARCH, "cardápio sazonal"),
    ("buscar no cérebro: jardinagem", Action.SEARCH, "jardinagem"),
    ("quais são minhas pendências", Action.INBOX, ""), ("como está a demanda?", Action.DEMAND_STATUS, ""),
    ("abrir canvas", Action.OPEN_PAGE, "integrate"),
    ("nova conversa", Action.NEW_CHAT, ""),
    ("Pluribus, crie um site para uma loja de sementes", Action.NEW_DEMAND, "crie um site para uma loja de sementes"),
    ("você pode fazer uma landing page sobre café especial?", Action.NEW_DEMAND,
     "você pode fazer uma landing page sobre café especial?"),
    ("Gere uma imagem de uma cafeteria ao amanhecer", Action.NEW_IMAGE, "Gere uma imagem de uma cafeteria ao amanhecer"),
    ("me faça um logo para a oficina", Action.NEW_IMAGE, "me faça um logo para a oficina"),
    ("peça ao Gemini uma imagem de trigo", Action.NEW_IMAGE, "peça ao Gemini uma imagem de trigo"),
    ("pergunte ao Gemini o que ele acha disso", Action.ASK_IA, "gemini"),
    ("pergunta pro codex: por que falhou?", Action.ASK_IA, "chatgpt"),
    ("mostre o site", Action.RUN_SITE, ""), ("rode a página", Action.RUN_SITE, ""),
    ("mostre a entrega", Action.OPEN_DELIVERY, ""), ("abra a demanda", Action.OPEN_DELIVERY, ""),
    ("leia o resultado para mim", Action.READ_DELIVERY, ""),
    ("salve a entrega no cérebro", Action.KEEP_DELIVERY, ""), ("pause a demanda", Action.PAUSE_DEMAND, ""),
    ("continue a demanda", Action.RESUME_DEMAND, ""), ("siga sem a imagem", Action.SKIP_IMAGE, ""),
    ("obrigado", Action.STOP, ""), ("o que você sabe fazer?", Action.HELP, ""),
])
def test_commands(text, action, argument):
    command = parse(text)
    assert command is not None and (command.action, command.argument) == (action, argument)


@pytest.mark.parametrize("text", [
    "", "abra o banco e transfira", "me explique que horas são melhores para plantar", "pare de fumar ajuda a saúde?",
    "o que é uma demanda", "salve o planeta", "apague meus arquivos", "obrigado pela ajuda, mas falta o título",
    "como está a demanda de pão no mercado", "como faço um site?", "faça um resumo do site da Embrapa",
    "abra o site da Embrapa", "qual imagem combina com o post?", "preciso de um site para comprar sementes",
    "pergunte menos e responda mais", "sim", "mostre o site da loja para o João"])
def test_everything_else_is_for_an_ia(text):
    assert parse(text) is None


def test_yes_and_no_only_when_that_is_all_that_was_said():
    for text in ("sim", "Pode!", "pode criar", "Pluribus, manda ver", "quero sim", "ok"):
        assert yes_or_no(text) is True
    assert yes_or_no("agora não") is False and yes_or_no("Não.") is False
    for text in ("pode explicar melhor?", "sim, mas mude o título", "não entendi", ""):
        assert yes_or_no(text) is None


def test_prompt_has_history_brain_and_only_the_last_message_as_the_request():
    chat = Chat.new(NOW)
    for role, text in (("user", "oi"), ("assistant", "olá"), ("system", "Abri o ChatGPT."), ("user", "e agora?")):
        chat = chat.add(Message(role, text, author="Claude"))
    context = BrainContext((Passage("a/b.md", "B", "Meta", "conteúdo"),))
    prompt = build_prompt(chat, "Claude", context, NOW, "nenhuma demanda", spoken=True)
    assert prompt.endswith("ÚLTIMA MENSAGEM DO USUÁRIO\ne agora?")
    assert "Usuário: oi" in prompt and "Claude: olá" in prompt and "Abri o ChatGPT" not in prompt
    assert "<<< a/b.md › Meta" in prompt and "voz alta" in prompt and "23/12/2026 10:00" in prompt


def test_proposals_are_taken_out_of_the_text_and_unknown_ones_ignored():
    block = '```json\n{"pluribus_acao": "%s", "texto": "Faça X"}\n```'
    assert parse_reply("Boa ideia.\n" + block % "criar_demanda") == ("Boa ideia.", "criar_demanda", "Faça X")
    assert parse_reply("Ok.\n" + block % "apagar_tudo") == ("Ok.", "", "")
    assert parse_reply('Ok {"pluribus_acao": "criar_demanda", "texto": "T"}') == ("Ok", "criar_demanda", "T")
    assert parse_reply(block % "gerar_imagem") == ("Posso gerar esta imagem.", "gerar_imagem", "Faça X")
    assert parse_reply("Ok.\n" + block % "ver_site") == ("Ok.", "", "")        # only Pluribus offers this one
    assert parse_reply("só texto") == ("só texto", "", "")


def test_speech_text_has_no_marks_and_stops_at_a_sentence():
    said = for_speech("**Olá**\n- item um\n```py\nx=1\n```\nveja https://a.b/c")
    assert "*" not in said and "x=1" not in said and "http" not in said and "item um" in said
    assert for_speech("Frase um. " * 200).endswith("O resto está na tela.")


def test_conversations_survive_and_damage_is_skipped(tmp_path):
    store = ChatStore(tmp_path)
    chat = Chat.new(NOW).add(Message("user", "Pergunta", files=("a.md",))).add(Message("assistant", "R", "Claude"))
    store.save(chat)
    assert store.load(chat.chat_id) == chat and store.list()[0]["title"] == "Pergunta"
    (tmp_path / "20260101-000000-abcd.json").write_text("{", encoding="utf-8")
    assert len(store.list()) == 1 and store.load("../x") is None
    store.remove(chat.chat_id)
    assert store.list() == [] and (tmp_path / "removidas" / f"{chat.chat_id}.json").exists()


def _tone(ms, volume):
    count = 16 * ms
    return array("h", [int(volume * math.sin(i / 5)) for i in range(count)]).tobytes()


def test_a_phrase_starts_with_the_voice_and_ends_with_the_pause():
    d = SpeechDetector()
    assert d.feed(_tone(800, 100)) is Heard.WAITING
    assert d.feed(_tone(1200, 8000)) is Heard.SPEAKING
    assert d.level > 0.5
    assert d.feed(_tone(400, 100)) is Heard.SPEAKING     # a short pause inside the phrase
    assert d.feed(_tone(800, 8000)) is Heard.SPEAKING
    assert d.feed(_tone(1200, 100)) is Heard.PHRASE
    seconds = len(d.audio) / 32000
    assert 3.2 < seconds < 4.0                            # with the moment before the first word


def test_a_click_is_not_a_phrase_and_silence_gives_up():
    d = SpeechDetector()
    d.feed(_tone(80, 9000))
    assert d.feed(_tone(1000, 50)) is Heard.WAITING
    assert d.feed(_tone(10_000, 50)) is Heard.NOTHING
    d.reset()
    assert d.feed(b"\0" * (CHUNK_BYTES // 2)) is Heard.WAITING


def test_a_document_proposed_in_an_old_chat_becomes_text(tmp_path):
    from pluribus.assistant.chat import Chat, ChatStore, Message
    store = ChatStore(tmp_path)
    store.save(Chat("20261223-010101-abcd", "2026-12-23T01:01:01", (
        Message("assistant", "Preparei.", "Claude", proposal="criar_documento", proposal_text="Texto longo"),
        Message("assistant", "Faço?", "Claude", proposal="criar_demanda", proposal_text="Pedido"))))
    old, demand = store.load("20261223-010101-abcd").messages
    assert (old.text, old.proposal) == ("Preparei.\n\nTexto longo", "") and demand.proposal == "criar_demanda"
