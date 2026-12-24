"""Read-only look at Windows accessibility preferences that affect the interface."""

from __future__ import annotations

import ctypes
import sys

SPI_GETCLIENTAREAANIMATION = 0x1042


def windows_animations_disabled() -> bool | None:
    """True when "Show animations in Windows" is off, False when on, None if unknown.

    Unknown (other OS, API failure) never forces anything: the user's own
    Pluribus setting still decides.
    """
    if sys.platform != "win32":
        return None
    try:
        enabled = ctypes.c_int(0)
        ok = ctypes.windll.user32.SystemParametersInfoW(
            SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(enabled), 0)
    except (AttributeError, OSError):
        return None
    if not ok:
        return None
    return not bool(enabled.value)


def effective_reduce_motion(user_choice: bool, system_disabled: bool | None) -> bool:
    """Motion is reduced if the user asked for it OR Windows has animations turned off."""
    return bool(user_choice) or system_disabled is True
