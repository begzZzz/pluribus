"""A new, empty brain for whoever does not have one yet (1.0).

Only creates: a folder that already exists is refused, and nothing is ever overwritten.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from pluribus.memory.service import ENTRY_FILE, PRIMARY_CONTEXT, THEME_FOLDERS

NAME = "Cerebro"
_ABOUT = {
    "Perfil": "Quem é você: o que faz, como prefere que falem com você, objetivos.",
    "Trabalho": "Sua profissão: processos, conceitos, modelos de texto.",
    "Projetos": "Um documento por projeto: objetivo, situação e próximos passos.",
    "Pessoal": "Interesses, casa, viagens, saúde. Pense bem antes de liberar esta área para as IAs.",
    "Inbox": "Entrada: o que ainda não tem lugar certo. O Pluribus deixa aqui o que precisa da sua revisão.",
    "Decisoes": "O que você decidiu, quando e por quê.",
    "Exportacoes-IA": "O contexto geral de cada IA, um arquivo para cada uma. O que elas aprendem com você entra no fim, com o seu aceite.",
    "Regras": "Como as IAs devem trabalhar para você: tom, limites, o que nunca fazer.",
}
_PROFILE = """# Contexto principal

> Preencha com as suas palavras. É o texto que mais ajuda as IAs a responderem do seu jeito.
> Não coloque senhas, números de documentos nem dados de outras pessoas.

## Quem sou

(Seu primeiro nome, o que faz, em que cidade ou região.)

## O que estou fazendo agora

(Dois ou três projetos ou objetivos atuais.)

## Como gosto das respostas

(Por exemplo: curtas, em português, com exemplos práticos.)
"""


def _about(folder: str) -> str:
    return _ABOUT[folder.split("-", 1)[-1]]


def create_brain(parent: Path, today: date) -> Path:
    """The new folder inside `parent`. Raises FileExistsError when there is already one with that name."""
    root = Path(parent) / NAME
    root.mkdir()
    listed = []
    for folder in THEME_FOLDERS:
        (root / folder).mkdir()
        listed.append(f"- **{folder}**: {_about(folder)}")
    (root / ENTRY_FILE).write_text(
        f"# Início\n\nAtualizado em {today:%d/%m/%Y}\n\nEsta pasta é o seu cérebro: arquivos de texto (.md) que as IAs do Pluribus "
        "consultam. Ela é só sua e fica neste PC. Abra e edite com qualquer programa de texto.\n\n## Áreas\n\n"
        + "\n".join(listed) + "\n", encoding="utf-8", newline="\n")
    (root / PRIMARY_CONTEXT).write_text(_PROFILE, encoding="utf-8", newline="\n")
    return root
