"""Read-only Windows discovery with an injectable Win32 boundary."""

from __future__ import annotations

import ctypes
import os
from dataclasses import dataclass
from enum import Enum
from typing import Protocol
from ctypes import wintypes

from .contracts import DesktopDiscoveryScan, PlatformConfig, WindowMatch
from .models import DiscoveryState


class WindowTitleStatus(str, Enum):
    TEXT = "text"
    EMPTY = "empty"
    CLOSED = "closed"
    INDETERMINATE = "indeterminate"


@dataclass(frozen=True)
class WindowTitleRead:
    status: WindowTitleStatus
    text: str = ""


@dataclass(frozen=True)
class ProcessIdentity:
    pid: int
    executable_name: str
    creation_time: int
    handle: object


class Win32DiscoveryApi(Protocol):
    """Small Win32 boundary; handles and titles are transient to one scan."""

    def enumerate_processes(self) -> tuple[tuple[int, str], ...]: ...
    def enumerate_windows(self) -> tuple[int, ...]: ...
    def is_window(self, hwnd: int) -> bool: ...
    def is_window_visible(self, hwnd: int) -> bool: ...
    def window_owner_pid(self, hwnd: int) -> int: ...
    def read_window_title(self, hwnd: int) -> WindowTitleRead: ...
    def open_process_identity(self, pid: int) -> ProcessIdentity: ...
    def process_is_running(self, identity: ProcessIdentity) -> bool: ...
    def window_class(self, hwnd: int) -> str | None: ...
    def close_process_identity(self, identity: ProcessIdentity) -> None: ...


class WindowsNativeDiscoveryApi:
    """Native implementation. It reads captions and process identity only."""

    def __init__(self) -> None:
        if os.name != "nt":
            raise OSError("Win32 discovery requires Windows")
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)

    def enumerate_processes(self) -> tuple[tuple[int, str], ...]:
        class Entry(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                        ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                        ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                        ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
                        ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]
        k = self.kernel32
        k.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
        k.Process32FirstW.restype = wintypes.BOOL
        k.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
        k.Process32NextW.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.CloseHandle.restype = wintypes.BOOL
        ctypes.set_last_error(0)
        snapshot = k.CreateToolhelp32Snapshot(0x2, 0)
        if snapshot == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        results = []
        try:
            entry = Entry()
            entry.dwSize = ctypes.sizeof(Entry)
            ctypes.set_last_error(0)
            if not k.Process32FirstW(snapshot, ctypes.byref(entry)):
                code = ctypes.get_last_error()
                if code != 18:
                    raise ctypes.WinError(code)
                return ()
            while True:
                results.append((int(entry.th32ProcessID), entry.szExeFile))
                ctypes.set_last_error(0)
                if not k.Process32NextW(snapshot, ctypes.byref(entry)):
                    code = ctypes.get_last_error()
                    if code not in (0, 18):
                        raise ctypes.WinError(code)
                    break
        finally:
            k.CloseHandle(snapshot)
        return tuple(results)

    def enumerate_windows(self) -> tuple[int, ...]:
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        windows: list[int] = []
        callback = callback_type(lambda hwnd, _data: windows.append(int(hwnd)) or True)
        self.user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
        self.user32.EnumWindows.restype = wintypes.BOOL
        ctypes.set_last_error(0)
        ctypes.set_last_error(0)
        if not self.user32.EnumWindows(callback, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        return tuple(windows)

    def is_window(self, hwnd: int) -> bool:
        self.user32.IsWindow.argtypes = [wintypes.HWND]
        self.user32.IsWindow.restype = wintypes.BOOL
        return bool(self.user32.IsWindow(hwnd))

    def is_window_visible(self, hwnd: int) -> bool:
        self.user32.IsWindowVisible.argtypes = [wintypes.HWND]
        self.user32.IsWindowVisible.restype = wintypes.BOOL
        return bool(self.user32.IsWindowVisible(hwnd))

    def window_owner_pid(self, hwnd: int) -> int:
        pid = wintypes.DWORD()
        self.user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self.user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        ctypes.set_last_error(0)
        if not self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)) or not pid.value:
            raise ctypes.WinError(ctypes.get_last_error() or 1400)
        return int(pid.value)

    def read_window_title(self, hwnd: int) -> WindowTitleRead:
        u = self.user32
        u.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        u.GetWindowTextLengthW.restype = ctypes.c_int
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetWindowTextW.restype = ctypes.c_int
        if not self.is_window(hwnd):
            return WindowTitleRead(WindowTitleStatus.CLOSED)
        owner_before = self.window_owner_pid(hwnd)
        ctypes.set_last_error(0)
        length = u.GetWindowTextLengthW(hwnd)
        error = ctypes.get_last_error()
        if length == 0:
            if not self.is_window(hwnd) or self.window_owner_pid(hwnd) != owner_before:
                return WindowTitleRead(WindowTitleStatus.CLOSED)
            if error:
                raise ctypes.WinError(error)
            return WindowTitleRead(WindowTitleStatus.EMPTY)
        buffer = ctypes.create_unicode_buffer(length + 1)
        ctypes.set_last_error(0)
        copied = u.GetWindowTextW(hwnd, buffer, length + 1)
        error = ctypes.get_last_error()
        if not self.is_window(hwnd) or self.window_owner_pid(hwnd) != owner_before:
            return WindowTitleRead(WindowTitleStatus.CLOSED)
        if copied == 0:
            if error:
                raise ctypes.WinError(error)
            return WindowTitleRead(WindowTitleStatus.INDETERMINATE)
        return WindowTitleRead(WindowTitleStatus.TEXT, buffer.value)

    def open_process_identity(self, pid: int) -> ProcessIdentity:
        k = self.kernel32
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.OpenProcess.restype = wintypes.HANDLE
        ctypes.set_last_error(0)
        handle = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
            k.QueryFullProcessImageNameW.restype = wintypes.BOOL
            image = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(image))
            if not k.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(size)):
                raise ctypes.WinError(ctypes.get_last_error())
            class FileTime(ctypes.Structure):
                _fields_ = [("low", wintypes.DWORD), ("high", wintypes.DWORD)]
            creation, exit_time, kernel, user = FileTime(), FileTime(), FileTime(), FileTime()
            k.GetProcessTimes.argtypes = [wintypes.HANDLE, ctypes.POINTER(FileTime), ctypes.POINTER(FileTime), ctypes.POINTER(FileTime), ctypes.POINTER(FileTime)]
            k.GetProcessTimes.restype = wintypes.BOOL
            if not k.GetProcessTimes(handle, ctypes.byref(creation), ctypes.byref(exit_time), ctypes.byref(kernel), ctypes.byref(user)):
                raise ctypes.WinError(ctypes.get_last_error())
            created = (creation.high << 32) | creation.low
            return ProcessIdentity(pid, os.path.basename(image.value), created, handle)
        except Exception:
            k.CloseHandle(handle)
            raise

    def process_is_running(self, identity: ProcessIdentity) -> bool:
        code = wintypes.DWORD()
        self.kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        self.kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        if not self.kernel32.GetExitCodeProcess(identity.handle, ctypes.byref(code)):
            raise ctypes.WinError(ctypes.get_last_error())
        return code.value == 259  # STILL_ACTIVE

    def window_class(self, hwnd: int) -> str | None:
        buffer = ctypes.create_unicode_buffer(512)
        self.user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        self.user32.GetClassNameW.restype = ctypes.c_int
        ctypes.set_last_error(0)
        length = self.user32.GetClassNameW(hwnd, buffer, len(buffer))
        if length == 0:
            error = ctypes.get_last_error()
            if error:
                raise ctypes.WinError(error)
            return None
        return buffer.value

    def close_process_identity(self, identity: ProcessIdentity) -> None:
        self.kernel32.CloseHandle(identity.handle)


class WindowsWindowProvider:
    """Legacy synchronous matcher. It reads only top-level window captions."""

    def find_matches(self, process_names: tuple[str, ...], title_markers: tuple[str, ...]) -> tuple[WindowMatch, ...]:
        if os.name != "nt":
            raise OSError("A descoberta nativa de janelas requer Windows.")
        api = WindowsNativeDiscoveryApi()
        expected = {name.casefold() for name in process_names}
        markers = tuple(marker.casefold() for marker in title_markers)
        matches = []
        for hwnd in api.enumerate_windows():
            if not api.is_window_visible(hwnd):
                continue
            owner_before = api.window_owner_pid(hwnd)
            title = api.read_window_title(hwnd)
            if title.status is not WindowTitleStatus.TEXT or not any(m in title.text.casefold() for m in markers):
                continue
            if not api.is_window(hwnd) or api.window_owner_pid(hwnd) != owner_before:
                continue
            identity = api.open_process_identity(owner_before)
            try:
                if (identity.pid == owner_before and identity.executable_name.casefold() in expected
                        and api.process_is_running(identity) and api.is_window(hwnd)
                        and api.window_owner_pid(hwnd) == owner_before):
                    matches.append(WindowMatch(identity.executable_name, ""))
            finally:
                api.close_process_identity(identity)
        return tuple(matches)


class WindowsDesktopDiscoveryProvider:
    """Correlate a live process identity and visible top-level window per scan."""

    ERROR_ACCESS_DENIED = 5
    ERROR_NO_MORE_FILES = 18

    def __init__(self, api: Win32DiscoveryApi | None = None) -> None:
        self._api = api

    @staticmethod
    def _state_for_error(error: OSError) -> DiscoveryState:
        if getattr(error, "winerror", None) in (5, 6, 87, 299, 1400):
            return DiscoveryState.INDETERMINATE
        return DiscoveryState.ERROR

    def discover(self, config: PlatformConfig) -> DesktopDiscoveryScan:
        if not config.desktop_process_names or not config.desktop_title_markers:
            return DesktopDiscoveryScan(DiscoveryState.INDETERMINATE, DiscoveryState.INDETERMINATE)
        try:
            api = self._api or WindowsNativeDiscoveryApi()
        except OSError:
            return DesktopDiscoveryScan(DiscoveryState.INDETERMINATE, DiscoveryState.INDETERMINATE)
        handles: list[ProcessIdentity] = []
        try:
            expected = {name.casefold() for name in config.desktop_process_names}
            identities: dict[int, ProcessIdentity] = {}
            # Expected executables often run as several processes. Aggregate
            # their outcomes by precedence instead of letting the last process
            # enumerated overwrite earlier ones: one confirmed live instance is
            # FOUND; otherwise the most severe failure wins (ERROR over
            # INDETERMINATE); only a complete, clean query is NOT_FOUND.
            process_failure: DiscoveryState | None = None

            def note_process_failure(state: DiscoveryState) -> None:
                nonlocal process_failure
                if state is DiscoveryState.ERROR or process_failure is None:
                    process_failure = state

            def current_process_state() -> DiscoveryState:
                if identities:
                    return DiscoveryState.FOUND
                return process_failure or DiscoveryState.NOT_FOUND

            try:
                process_entries = api.enumerate_processes()
            except OSError as error:
                process_entries = ()
                note_process_failure(self._state_for_error(error))
            for pid, snapshot_name in process_entries:
                if snapshot_name.casefold() not in expected:
                    continue
                try:
                    identity = api.open_process_identity(pid)
                    handles.append(identity)
                    if identity.pid != pid or identity.executable_name.casefold() != snapshot_name.casefold():
                        note_process_failure(DiscoveryState.INDETERMINATE)
                        continue
                    if not api.process_is_running(identity):
                        note_process_failure(DiscoveryState.INDETERMINATE)
                        continue
                    identities[pid] = identity
                except OSError as error:
                    note_process_failure(self._state_for_error(error))
            try:
                windows = api.enumerate_windows()
            except OSError as error:
                return DesktopDiscoveryScan(
                    current_process_state(), self._state_for_error(error), error=type(error).__name__
                )
            markers = tuple(value.casefold() for value in config.desktop_title_markers)
            association_indeterminate = False
            for hwnd in windows:
                try:
                    if not api.is_window(hwnd):
                        association_indeterminate = True
                        continue
                    owner_before = api.window_owner_pid(hwnd)
                    if not api.is_window_visible(hwnd):
                        continue
                    title = api.read_window_title(hwnd)
                    if title.status is WindowTitleStatus.CLOSED:
                        association_indeterminate = True
                        continue
                    if title.status is WindowTitleStatus.INDETERMINATE:
                        association_indeterminate = True
                        continue
                    if title.status is WindowTitleStatus.EMPTY:
                        continue
                    if not any(marker in title.text.casefold() for marker in markers):
                        continue
                    # A title marker alone is not a Desktop window: browser
                    # tabs and unrelated programs may carry the same word. The
                    # window counts only once its owner is an expected,
                    # confirmed process; otherwise it is ignored or, when the
                    # owner cannot be resolved, kept inconclusive.
                    owner_after = api.window_owner_pid(hwnd)
                    if owner_before != owner_after or not api.is_window(hwnd):
                        association_indeterminate = True
                        continue
                    identity = identities.get(owner_after)
                    if identity is None:
                        # Resolve a marker-bearing window's live owner. A process
                        # omitted from the earlier snapshot may have exited or
                        # appeared mid-scan; do not turn that race into absence.
                        live = api.open_process_identity(owner_after)
                        handles.append(live)
                        if live.executable_name.casefold() in expected:
                            association_indeterminate = True
                            note_process_failure(DiscoveryState.INDETERMINATE)
                        continue
                    live = api.open_process_identity(owner_after)
                    handles.append(live)
                    if (live.creation_time != identity.creation_time
                            or live.executable_name.casefold() != identity.executable_name.casefold()
                            or not api.process_is_running(live)
                            or not api.is_window(hwnd)
                            or api.window_owner_pid(hwnd) != owner_after):
                        association_indeterminate = True
                        continue
                    klass = api.window_class(hwnd)
                    if (not api.process_is_running(live) or not api.is_window(hwnd)
                            or api.window_owner_pid(hwnd) != owner_after):
                        association_indeterminate = True
                        continue
                    return DesktopDiscoveryScan(
                        DiscoveryState.FOUND, DiscoveryState.FOUND, True,
                        executable_name=live.executable_name, window_class=klass,
                    )
                except OSError as error:
                    state = self._state_for_error(error)
                    if state is DiscoveryState.ERROR:
                        return DesktopDiscoveryScan(
                            current_process_state(), DiscoveryState.ERROR, error=type(error).__name__
                        )
                    association_indeterminate = True
            # A confirmed window returns FOUND above. Reaching this point means
            # no window of an expected process was confirmed.
            window_state = DiscoveryState.INDETERMINATE if association_indeterminate else DiscoveryState.NOT_FOUND
            return DesktopDiscoveryScan(current_process_state(), window_state)
        except OSError as error:
            state = self._state_for_error(error)
            return DesktopDiscoveryScan(state, state, error=type(error).__name__)
        finally:
            for identity in handles:
                try:
                    api.close_process_identity(identity)
                except Exception:
                    pass
