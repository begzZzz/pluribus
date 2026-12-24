"""Secrets the user types (1.0): in the Windows Credential Manager, encrypted for this Windows user.

Never in settings.json, in the log or on the screen. Outside Windows (tests, development) a secret lives
only while the program is open.
"""

from __future__ import annotations

import ctypes
import logging
import os

log = logging.getLogger(__name__)
_PREFIX = "Pluribus/"
_NOT_FOUND = 1168


class MemorySecrets:
    lasting = False

    def __init__(self) -> None:
        self._values: dict[str, str] = {}

    def get(self, name: str) -> str:
        return self._values.get(name, "")

    def set(self, name: str, value: str) -> bool:
        self._values[name] = value
        return True

    def forget(self, name: str) -> bool:
        self._values.pop(name, None)
        return True


class _FileTime(ctypes.Structure):
    _fields_ = [("low", ctypes.c_uint32), ("high", ctypes.c_uint32)]


class _Credential(ctypes.Structure):      # CREDENTIALW
    _fields_ = [("Flags", ctypes.c_uint32), ("Type", ctypes.c_uint32), ("TargetName", ctypes.c_wchar_p),
                ("Comment", ctypes.c_wchar_p), ("LastWritten", _FileTime), ("CredentialBlobSize", ctypes.c_uint32),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)), ("Persist", ctypes.c_uint32),
                ("AttributeCount", ctypes.c_uint32), ("Attributes", ctypes.c_void_p),
                ("TargetAlias", ctypes.c_wchar_p), ("UserName", ctypes.c_wchar_p)]


class WindowsSecrets:
    """Generic credentials: they show up in Painel de Controle > Gerenciador de Credenciais as "Pluribus/..."."""
    lasting = True

    def __init__(self) -> None:
        api = ctypes.WinDLL("advapi32", use_last_error=True)
        self._read, self._write, self._delete, self._free = api.CredReadW, api.CredWriteW, api.CredDeleteW, api.CredFree
        self._read.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.POINTER(_Credential))]
        self._write.argtypes = [ctypes.POINTER(_Credential), ctypes.c_uint32]
        self._delete.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32]
        self._free.argtypes, self._free.restype = [ctypes.c_void_p], None
        for call in (self._read, self._write, self._delete):
            call.restype = ctypes.c_int

    def get(self, name: str) -> str:
        found = ctypes.POINTER(_Credential)()
        if not self._read(_PREFIX + name, 1, 0, ctypes.byref(found)):
            if ctypes.get_last_error() != _NOT_FOUND:
                log.warning("Cofre do Windows: leitura falhou (%d)", ctypes.get_last_error())
            return ""
        try:
            item = found.contents
            return ctypes.string_at(item.CredentialBlob, item.CredentialBlobSize).decode("utf-8", "replace")
        finally:
            self._free(found)

    def set(self, name: str, value: str) -> bool:
        data = value.encode("utf-8")
        blob = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
        item = _Credential(Type=1, TargetName=_PREFIX + name, CredentialBlobSize=len(data), Persist=2, UserName="Pluribus",
                           CredentialBlob=ctypes.cast(blob, ctypes.POINTER(ctypes.c_ubyte)))
        done = bool(self._write(ctypes.byref(item), 0))
        if not done:
            log.warning("Cofre do Windows: gravação falhou (%d)", ctypes.get_last_error())
        return done

    def forget(self, name: str) -> bool:
        return bool(self._delete(_PREFIX + name, 1, 0)) or ctypes.get_last_error() == _NOT_FOUND


def default_secrets():
    if os.name == "nt":
        try:
            return WindowsSecrets()
        except (OSError, AttributeError):
            log.exception("Cofre do Windows indisponível")
    return MemorySecrets()
