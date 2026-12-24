# Créditos

## Open Ultron

A tela do assistente e a detecção de fala do Pluribus 1.0 foram inspiradas no Open Ultron
(https://github.com/codeWithNitish01/OpenUltron), Copyright 2026 Nitish, sob a licença Apache 2.0.
O Open Ultron deriva do OpenJarvis (https://github.com/open-jarvis/OpenJarvis), Copyright The OpenJarvis
Authors and contributors, também Apache 2.0.

O que foi aproveitado:

- `src/pluribus/assistant/listening.py`: adaptação das regras de escuta (limiar que acompanha o ruído do
  ambiente e o trecho guardado antes da primeira palavra). O arquivo diz o que mudou.
- `src/pluribus/assistant/intents.py`: a ideia de comandos instantâneos, reescrita para o português.
- `src/pluribus/desktop/qml/AssistantView.qml`: a organização da tela (núcleo vivo no centro, conversa, painéis e
  uma barra para digitar ou falar), redesenhada em QML com a identidade do Pluribus.

Nenhuma imagem, voz, marca ou modelo do Open Ultron foi incluído. O texto da licença está em
`licencas/APACHE-2.0.txt`. O Open Ultron e o OpenJarvis não têm vínculo com o Pluribus nem o endossam.

## O que vai no instalador

- Python (PSF), distribuído pelo projeto python-build-standalone.
- Qt e PySide6 (LGPL 3.0), em arquivos separados, que podem ser trocados. Os módulos do Qt que só existem sob a GPL ficam de fora.
- xterm.js (MIT): `src/pluribus/desktop/web/terminal/vendor/LICENSE-xterm.txt`.
- As outras bibliotecas, com as suas licenças, estão em `AVISOS-DE-TERCEIROS.txt`, na pasta de instalação.

## O que só é baixado se você ativar a voz

- faster-whisper e o modelo Whisper (MIT).
- Vozes neurais: Piper `faber`, `cadu` e `jeff` (dados CC0, segundo os cartões dos modelos) e Kokoro-82M (Apache 2.0).
- O motor kokoro-onnx (MIT), que usa o phonemizer e o espeak-ng (GPL 3.0). O Pluribus não os distribui: eles vêm do repositório
  oficial de pacotes do Python, direto para o seu PC, quando você escolhe uma voz neural.

Desenvolvido por begzzZ, com apoio do Claude e do Codex.
