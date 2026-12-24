"""The command the IAs of the Pluribus terminals use to talk to each other in plain sight (1.0).

    python -m pluribus.conversar --de claude --para codex "mensagem"
    python -m pluribus.conversar --esperar t3
    python -m pluribus.conversar --de claude --demanda "o que o time deve fazer"
    python -m pluribus.conversar --rodar projetos/meu-site
    python -m pluribus.conversar --de claude --imagem "descrição da imagem"          (com --para agy, o Gemini gera)
    python -m pluribus.conversar --de claude --para codex --anexar imagens/imagem-1.png "o que acha?"
    python -m pluribus.conversar --de claude --cerebro "assunto"        (sem assunto: lista os documentos)
    python -m pluribus.conversar --de claude --ler 03-Projetos/exemplo.md
    python -m pluribus.conversar --de claude --guardar "texto"          (o usuário decide)
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from pluribus.bridge.client import BridgeClient, BridgeUnavailable

VARIABLE = "PLURIBUS_CONVERSA"
WAIT_S = 100       # the command-line IAs cut a command after about two minutes


def wait(client: BridgeClient, key: str, seconds: float) -> int:
    deadline = time.monotonic() + seconds
    while True:
        reply = client.request("talk_result", id=key)
        if not reply.get("ok"):
            print(reply.get("error", "Não deu certo."), file=sys.stderr)
            return 1
        if reply["state"] == "done":
            print(f"{reply['from']} respondeu:\n\n{reply['text']}")
            return 0
        if reply["state"] == "failed":
            print(f"{reply['from']} não respondeu: {reply['text']}.", file=sys.stderr)
            return 1
        if time.monotonic() >= deadline:
            print(f"{reply.get('note') or reply['from'] + ' ainda está escrevendo.'} "
                  f"Para buscar a resposta, rode o mesmo comando só com: --esperar {key}")
            return 0
        time.sleep(0.5)


def main(arguments: list[str] | None = None, wait_s: float = WAIT_S) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="pluribus.conversar", description="Fala com outra IA do Pluribus, à vista do usuário.")
    parser.add_argument("--para", help="claude, codex ou agy")
    parser.add_argument("--de", default="", help="quem está falando: claude, codex ou agy")
    parser.add_argument("--arquivo", help="arquivo UTF-8 com a mensagem")
    parser.add_argument("--esperar", metavar="ID", help="busca a resposta de uma mensagem já enviada")
    parser.add_argument("--demanda", action="store_true", help="propõe uma demanda para o time inteiro")
    parser.add_argument("--imagem", action="store_true", help="pede uma imagem ao ChatGPT, ou ao Gemini com --para agy")
    parser.add_argument("--anexar", metavar="IMAGEM", help="envia também uma imagem da pasta dos terminais")
    parser.add_argument("--cerebro", action="store_true", help="procura no cérebro do usuário")
    parser.add_argument("--ler", metavar="DOCUMENTO", help="lê um documento do cérebro")
    parser.add_argument("--guardar", action="store_true", help="propõe guardar um texto no cérebro")
    parser.add_argument("--rodar", metavar="PASTA", help="mostra uma página ou site no Pluribus")
    parser.add_argument("mensagem", nargs="*")
    options = parser.parse_args(arguments)
    name = os.environ.get(VARIABLE)
    if not name:
        print("Este comando só funciona num terminal aberto dentro do Pluribus.", file=sys.stderr)
        return 1
    name, _, key = name.partition("#")          # Windows shows the name of a pipe to any program; the key, only to this terminal
    client = BridgeClient(name, key=key)
    try:
        if options.esperar:
            return wait(client, options.esperar, wait_s)
        if options.rodar:
            reply = client.request("talk_run", text=str(Path(options.rodar).resolve()))
            print("A página está aberta no Pluribus." if reply.get("ok") else reply.get("error", "Não deu certo."),
                  file=sys.stdout if reply.get("ok") else sys.stderr)
            return 0 if reply.get("ok") else 1
        text = Path(options.arquivo).read_text(encoding="utf-8-sig") if options.arquivo else " ".join(options.mensagem)
        if options.cerebro or options.ler:
            reply = client.request("talk_read" if options.ler else "talk_brain",
                                   **{"from": options.de, "text": options.ler or text})
            print(reply.get("text", "") if reply.get("ok") else reply.get("error", "Não deu certo."),
                  file=sys.stdout if reply.get("ok") else sys.stderr)
            return 0 if reply.get("ok") else 1
        if not (options.para or options.demanda or options.imagem or options.guardar) or not text.strip():
            parser.error("informe --para, --demanda, --imagem ou --guardar, e o texto")
        if options.demanda:
            reply = client.request("talk_demand", **{"from": options.de, "text": text})
        elif options.guardar:
            reply = client.request("talk_keep", **{"from": options.de, "text": text})
        elif options.imagem:
            reply = client.request("talk_image", **{"to": options.para or "", "from": options.de, "text": text})
        else:
            image = str(Path(options.anexar).resolve()) if options.anexar else ""
            reply = client.request("talk", **{"to": options.para, "from": options.de, "text": text, "image": image})
        if not reply.get("ok"):
            print(reply.get("error", "Não deu certo."), file=sys.stderr)
            return 1
        return wait(client, reply["id"], wait_s)
    except (BridgeUnavailable, OSError, UnicodeDecodeError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
