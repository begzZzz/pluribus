# Pluribus

**Suas IAs trabalhando juntas, com a sua memória, no seu computador.**

O Pluribus é um aplicativo para Windows que reúne o Claude, o ChatGPT e o Gemini num time. Você pede uma coisa; uma IA planeja, as outras
fazem, revisam e votam, e a entrega volta pronta. Todas consultam o mesmo **cérebro**: uma pasta sua, de arquivos de texto, com o que
você quer que elas saibam.

[![Assista ao vídeo de um minuto](docs/capa.jpg)](docs/pluribus.mp4)

<sub>Clique para ver o vídeo de um minuto.</sub>

## O que ele faz

![Tela inicial do Pluribus](src/pluribus/desktop/manual/inicio.webp)

- **Assistente** por texto ou voz, que escolhe a IA certa para cada pergunta.
- **Demandas**: um time planeja, executa, critica e corrige. Sites abrem rodando, e imagens saem do ChatGPT ou do Gemini.
- **Cérebro** em Markdown: as IAs leem o que você liberar e só gravam com o seu aceite. Dá para desfazer.
- **Fechar o dia**: um resumo do que foi feito e aprendido, que atualiza o contexto de cada IA.
- **Terminais** lado a lado, em que as IAs conversam à vista.

## Instalar

1. Baixe o `Pluribus-Instalador` na página de [Releases](https://github.com/begzZzz/pluribus/releases).
2. Abra o arquivo. O Windows pode mostrar "O Windows protegeu o computador", porque o instalador ainda não tem assinatura digital paga.
   Se você baixou desta página, clique em **Mais informações** e em **Executar assim mesmo**. O SHA-256 de cada versão está ao lado do arquivo.
   Para conferir, abra o PowerShell na pasta do download e rode `Get-FileHash .\Pluribus-Instalador-1.0.0.exe`: o código tem de ser igual.
   Passe adiante só o instalador, nunca a pasta já instalada: ela guarda o seu nome de usuário do Windows.
3. Na primeira abertura, o Pluribus cria o seu cérebro e ajuda a ligar as IAs.

Precisa do Windows 10 (1809) ou 11, de 64 bits, e de uma conta em pelo menos uma das IAs. O manual completo está dentro do aplicativo, em
**Configurações > Abrir o manual**.

## Suas contas, seus custos

O Pluribus é gratuito e não tem servidor próprio. Ele usa os programas oficiais de cada empresa, instalados e conectados por você:

| IA | Programa | Como entrar |
|---|---|---|
| ChatGPT | Codex CLI | Login na sua conta do ChatGPT, na página da OpenAI, ou chave de API |
| Gemini | Antigravity CLI | Login na sua conta Google |
| Claude | Claude Code | Chave de API do Claude Console |
| Voz (opcional) | ElevenLabs | A sua chave; há vozes gratuitas que rodam no PC |

O uso conta no limite ou na fatura da sua conta. Cada serviço tem os próprios termos, que valem para você e podem mudar.

## Privacidade

Cérebro, conversas, demandas e configurações ficam no seu PC. Vai para uma IA só o que a pergunta precisa, conforme o que você liberou. As
chaves ficam no Gerenciador de Credenciais do Windows. O Pluribus não coleta nada.

As IAs erram. Confira o que elas entregam antes de usar, sobretudo em assuntos de saúde, dinheiro e lei.

## Para quem programa

Python 3.12, PySide6 e QML.

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install --require-hashes -r instalador\versoes.txt
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest
.venv\Scripts\python -m pluribus.desktop
```

O instalador é montado por `instalador\construir.ps1`. A cada mudança, o GitHub Actions roda os testes, monta o instalador, instala numa
máquina limpa, abre o aplicativo e desinstala.

## Licença

Copyright 2026 begzzZ. Código sob a [Apache 2.0](LICENSE). Créditos em [CREDITOS.md](CREDITOS.md). O instalador leva o Qt e o PySide6 sob a LGPL 3.0 e outros programas
livres, listados em `AVISOS-DE-TERCEIROS.txt`.

Projeto independente. Não é feito, apoiado nem patrocinado por Anthropic, OpenAI, Google, Meta ou ElevenLabs. Os nomes citados são marcas dos
seus donos.

---

**In English:** Pluribus is a free, open-source Windows app (interface in Brazilian Portuguese) that lets Claude, ChatGPT and Gemini work as a
team over your own Markdown knowledge base, using each vendor's official command-line program and your own accounts.
