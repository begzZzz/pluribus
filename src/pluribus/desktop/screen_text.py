"""Long lines on the screen (1.0). Drawing a paragraph takes time that grows with the square of its
size: one of 140 thousand characters froze the window for 25 seconds. Only what is shown is broken;
what is sent, copied and saved keeps the original text."""

from __future__ import annotations

import re

LINE = 1_500
_LONG = re.compile(rf"[^\n]{{{LINE + 1},}}")


def _break(match: re.Match) -> str:
    line, pieces = match.group(), []
    while len(line) > LINE:
        at = line.rfind(" ", LINE // 2, LINE)
        cut = at + 1 if at > 0 else LINE
        pieces.append(line[:cut].rstrip(" "))
        line = line[cut:]
    return "\n".join([*pieces, line])


def for_screen(text: str) -> str:
    return _LONG.sub(_break, text)
