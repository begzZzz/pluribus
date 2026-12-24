from dataclasses import fields
from threading import Event, Thread

import pytest

from pluribus.intelligences import build_adapters
from pluribus.intelligences.contracts import DesktopDiscoveryScan
from pluribus.intelligences.discovery import observe_desktop
from pluribus.intelligences.models import (
    AuthorizationState, CapabilityState, DiscoveryState, EnvironmentObservation, Surface, TechnicalAccessState,
    UserAvailabilityState,
)
from pluribus.intelligences.policies import PolicyClass
from pluribus.intelligences.service import IntelligenceCatalogService
from pluribus.desktop.app import MainWindow
from pluribus.intelligences.windows import (
    ProcessIdentity, WindowTitleRead, WindowTitleStatus,
    WindowsDesktopDiscoveryProvider,
)


class StaticDesktopProvider:
    def __init__(self, scan=None, error=None):
        self.scan = scan
        self.error = error
        self.configs = []

    def discover(self, config):
        self.configs.append(config)
        if self.error:
            raise self.error
        return self.scan


def adapter_and_provider(scan=None, error=None):
    adapter = next(item for item in build_adapters() if item.config.platform_id == "chatgpt")
    return adapter, StaticDesktopProvider(scan, error)


def test_process_and_corresponding_window_are_found():
    adapter, provider = adapter_and_provider(DesktopDiscoveryScan(
        DiscoveryState.FOUND, DiscoveryState.FOUND, True,
        executable_name="ChatGPT.exe", window_class="Chrome_WidgetWin_1",
    ))
    result = observe_desktop(adapter, provider)
    assert result.discovery_state is DiscoveryState.FOUND
    assert result.process_state is DiscoveryState.FOUND
    assert result.window_state is DiscoveryState.FOUND
    assert result.executable_name == "ChatGPT.exe"
    assert result.window_class == "Chrome_WidgetWin_1"
    assert provider.configs == [adapter.config]


def test_process_without_matching_window_preserves_partial_states():
    adapter, provider = adapter_and_provider(DesktopDiscoveryScan(
        DiscoveryState.FOUND, DiscoveryState.NOT_FOUND,
    ))
    result = observe_desktop(adapter, provider)
    assert result.discovery_state is DiscoveryState.NOT_FOUND
    assert result.process_state is DiscoveryState.FOUND
    assert result.window_state is DiscoveryState.NOT_FOUND


def test_matching_title_without_expected_process_is_not_a_desktop_match():
    adapter, provider = adapter_and_provider(DesktopDiscoveryScan(
        DiscoveryState.NOT_FOUND, DiscoveryState.FOUND,
        executable_name="Unrelated.exe", window_class="WindowClass",
    ))
    result = observe_desktop(adapter, provider)
    assert result.discovery_state is DiscoveryState.NOT_FOUND
    assert result.process_state is DiscoveryState.NOT_FOUND
    assert result.window_state is DiscoveryState.FOUND
    assert result.executable_name is None


def test_expected_process_and_title_marker_must_belong_to_same_window_owner():
    adapter, provider = adapter_and_provider(DesktopDiscoveryScan(
        DiscoveryState.FOUND, DiscoveryState.FOUND,
        matching_pair=False,
        executable_name="ChatGPT.exe",
    ))
    result = observe_desktop(adapter, provider)
    assert result.discovery_state is DiscoveryState.NOT_FOUND
    assert result.process_state is DiscoveryState.FOUND
    assert result.window_state is DiscoveryState.FOUND


def test_unexpected_executable_cannot_confirm_a_pair():
    adapter, provider = adapter_and_provider(DesktopDiscoveryScan(
        DiscoveryState.FOUND, DiscoveryState.FOUND, True,
        executable_name="ChatGPT-helper.exe",
    ))
    result = observe_desktop(adapter, provider)
    assert result.discovery_state is DiscoveryState.ERROR
    assert result.executable_name is None


def test_access_denied_is_indeterminate_not_not_found():
    error = OSError("access denied")
    error.winerror = 5
    adapter, provider = adapter_and_provider(error=error)
    result = observe_desktop(adapter, provider)
    assert result.discovery_state is DiscoveryState.INDETERMINATE
    assert result.process_state is DiscoveryState.INDETERMINATE
    assert result.window_state is DiscoveryState.INDETERMINATE


def test_win32_query_failure_is_reported_as_error():
    adapter, provider = adapter_and_provider(error=OSError("EnumWindows failed"))
    result = observe_desktop(adapter, provider)
    assert result.discovery_state is DiscoveryState.ERROR
    assert result.process_state is DiscoveryState.ERROR
    assert result.window_state is DiscoveryState.ERROR
    assert result.error == "OSError"


def test_isolation_or_unresolved_owner_keeps_result_indeterminate():
    adapter, provider = adapter_and_provider(DesktopDiscoveryScan(
        DiscoveryState.FOUND, DiscoveryState.INDETERMINATE,
    ))
    result = observe_desktop(adapter, provider)
    assert result.discovery_state is DiscoveryState.INDETERMINATE
    assert result.process_state is DiscoveryState.FOUND
    assert result.window_state is DiscoveryState.INDETERMINATE


def test_technical_failure_is_not_hidden_by_another_indeterminate_component():
    adapter, provider = adapter_and_provider(DesktopDiscoveryScan(
        DiscoveryState.ERROR, DiscoveryState.INDETERMINATE,
        error="OSError",
    ))
    result = observe_desktop(adapter, provider)
    assert result.discovery_state is DiscoveryState.ERROR
    assert result.process_state is DiscoveryState.ERROR
    assert result.window_state is DiscoveryState.INDETERMINATE


def test_unknown_window_class_and_version_do_not_become_inferred_values():
    adapter, provider = adapter_and_provider(DesktopDiscoveryScan(
        DiscoveryState.FOUND, DiscoveryState.FOUND, True,
        executable_name="ChatGPT.exe",
    ))
    result = observe_desktop(adapter, provider)
    assert result.discovery_state is DiscoveryState.FOUND
    assert result.window_class is None
    assert result.version is None
    assert result.application_build is None


def test_result_has_no_pid_hwnd_or_complete_window_title():
    adapter, provider = adapter_and_provider(DesktopDiscoveryScan(
        DiscoveryState.FOUND, DiscoveryState.FOUND, True,
        executable_name="ChatGPT.exe", window_class="WindowClass",
    ))
    result = observe_desktop(adapter, provider)
    field_names = {item.name for item in fields(result)}
    assert not {"pid", "process_id", "hwnd", "window_handle", "window_title", "title"} & field_names
    assert "ChatGPT.exe" in result.evidence or result.executable_name == "ChatGPT.exe"
    assert result.evidence == "Processo e janela Desktop correspondentes detectados; autenticação e conteúdo não consultados."


def test_free_form_provider_strings_are_not_retained_as_discovery_metadata():
    adapter, provider = adapter_and_provider(DesktopDiscoveryScan(
        DiscoveryState.ERROR, DiscoveryState.ERROR,
        window_class="Chat title with private text",
        error="OSError: private process path",
    ))
    result = observe_desktop(adapter, provider)
    assert result.discovery_state is DiscoveryState.ERROR
    assert result.window_class is None
    assert result.error == "ProviderError"
    assert "private" not in result.evidence.casefold()


def test_discovery_refresh_does_not_change_capabilities_evidence_or_authorization():
    adapters = build_adapters()

    class FoundProvider:
        def discover(self, config):
            return DesktopDiscoveryScan(
                DiscoveryState.FOUND, DiscoveryState.FOUND, True,
                executable_name=config.desktop_process_names[0],
                window_class="WindowClass",
            )

    service = IntelligenceCatalogService(adapters, FoundProvider())
    before = {
        record.platform_id: record.capabilities
        for record in service.catalog.all()
    }
    observations = service.refresh()
    after = service.catalog.all()
    assert all(item.discovery_state is DiscoveryState.FOUND
               for item in observations if item.surface is Surface.DESKTOP)
    assert {record.platform_id: record.capabilities for record in after} == before
    for record in after:
        for capability in record.capabilities:
            assert capability.evidence_records == ()
            assert capability.user_availability is UserAvailabilityState.UNKNOWN
            assert capability.technical_access is TechnicalAccessState.PROPOSED
            assert capability.authorization is AuthorizationState.UNKNOWN
            assert service.policy_gate.classify([capability], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED


def test_all_four_adapter_profiles_are_explicit_and_extensible():
    adapters = build_adapters()
    assert {item.config.platform_id for item in adapters} == {"chatgpt", "gemini", "claude", "muse"}
    assert all(item.config.desktop_process_names for item in adapters)
    assert all(item.config.desktop_title_markers for item in adapters)
    assert adapters[3].config.desktop_process_names == ("Muse.Root.exe",)
    assert adapters[2].config.desktop_process_names == ("Claude.exe",)


def test_desktop_profile_supports_multiple_executables_and_markers():
    from pluribus.intelligences.contracts import PlatformAdapter, PlatformConfig

    config = PlatformConfig(
        "future_assistant", "Future Assistant", "https://example.invalid",
        ("assistant.exe",), ("assistant",), "test only",
        desktop_process_names=("assistant.exe", "assistant-beta.exe"),
        desktop_title_markers=("assistant", "future ai"),
    )
    provider = StaticDesktopProvider(DesktopDiscoveryScan(
        DiscoveryState.FOUND, DiscoveryState.FOUND, True,
        executable_name="assistant-beta.exe",
    ))
    adapter = PlatformAdapter(config, next(iter(build_adapters())).window_provider)
    result = observe_desktop(adapter, provider)
    assert result.discovery_state is DiscoveryState.FOUND
    assert result.executable_name == "assistant-beta.exe"


def test_substring_executable_name_is_rejected_by_exact_comparison():
    adapter, provider = adapter_and_provider(DesktopDiscoveryScan(
        DiscoveryState.FOUND, DiscoveryState.FOUND, True,
        executable_name="NotChatGPT.exe",
    ))
    result = observe_desktop(adapter, provider)
    assert result.discovery_state is DiscoveryState.ERROR
    assert result.executable_name is None


@pytest.mark.parametrize(("state", "label"), [
    (DiscoveryState.FOUND, "FOUND"),
    (DiscoveryState.NOT_FOUND, "NOT_FOUND"),
    (DiscoveryState.INDETERMINATE, "INDETERMINATE"),
    (DiscoveryState.ERROR, "ERROR"),
    (None, "não consultado"),
])
def test_ui_text_preserves_each_discovery_state(state, label):
    assert label in MainWindow._discovery_state_text(state)
    assert label in MainWindow._component_state_text(state, "processo")
    assert label in MainWindow._component_state_text(state, "janela")


@pytest.mark.parametrize("state", list(DiscoveryState))
def test_component_text_never_claims_a_matching_pair(state):
    # A process or window found on its own is not a confirmed pair.
    for component in ("processo", "janela"):
        assert "correspondentes" not in MainWindow._component_state_text(state, component)


def test_partial_states_render_without_pair_claim(tmp_path):
    from PySide6.QtWidgets import QApplication
    from pluribus.memory import MemoryService
    app = QApplication.instance() or QApplication([])

    class TrayProvider:
        def discover(self, config):
            return DesktopDiscoveryScan(DiscoveryState.FOUND, DiscoveryState.NOT_FOUND)

    window = MainWindow(MemoryService(tmp_path),
                        IntelligenceCatalogService(desktop_discovery_provider=TrayProvider()))
    window.refresh_intelligences()
    text = window.environment_labels["chatgpt"].text()
    assert "processo: FOUND — processo encontrado" in text
    assert "janela: NOT_FOUND — janela não encontrada" in text
    assert "processo e janela correspondentes" not in text
    window.close()


def test_legacy_environment_observation_without_discovery_states_remains_compatible():
    observation = EnvironmentObservation(Surface.DESKTOP)
    assert observation.discovery_state is None
    assert observation.process_state is None
    assert observation.window_state is None


def test_environment_observation_rejects_partial_or_incoherent_discovery_states():
    with pytest.raises(ValueError):
        EnvironmentObservation(Surface.DESKTOP, discovery_state=DiscoveryState.FOUND)
    with pytest.raises(ValueError):
        EnvironmentObservation(
            Surface.DESKTOP,
            discovery_state=DiscoveryState.FOUND,
            process_state=DiscoveryState.FOUND,
            window_state=DiscoveryState.NOT_FOUND,
        )


class FakeWin32Api:
    """In-memory Win32 boundary fake; provider correlation code runs unchanged."""

    def __init__(self, processes=(), windows=(), *, title_status=None, errors=None,
                 creation_times=None, class_names=None, running=None):
        self.processes = tuple(processes)
        self.windows = tuple(windows)
        self.titles = {hwnd: (owner, title) for hwnd, owner, title in windows}
        self.title_status = title_status or {}
        self.errors = errors or {}
        self.creation_times = creation_times or {}
        self.class_names = class_names or {}
        self.running = running or {}
        self.running_counts = {}
        self.open_counts = {}
        self.closed = []

    def _raise(self, operation):
        error = self.errors.get(operation)
        if error:
            raise error

    def enumerate_processes(self):
        self._raise("enumerate_processes")
        return self.processes

    def enumerate_windows(self):
        self._raise("enumerate_windows")
        return tuple(self.titles)

    def is_window(self, hwnd):
        self._raise("is_window")
        return hwnd in self.titles

    def is_window_visible(self, hwnd):
        return hwnd in self.titles

    def window_owner_pid(self, hwnd):
        self._raise("window_owner_pid")
        if hwnd not in self.titles:
            error = OSError("window destroyed")
            error.winerror = 1400
            raise error
        return self.titles[hwnd][0]

    def read_window_title(self, hwnd):
        self._raise("read_window_title")
        status = self.title_status.get(hwnd)
        if status:
            return WindowTitleRead(status)
        title = self.titles[hwnd][1]
        return WindowTitleRead(WindowTitleStatus.TEXT, title) if title else WindowTitleRead(WindowTitleStatus.EMPTY)

    def open_process_identity(self, pid):
        self._raise("open_process_identity")
        name = next((name for candidate, name in self.processes if candidate == pid), None)
        if name is None:
            name = self.titles[next(hwnd for hwnd, (owner, _) in self.titles.items() if owner == pid)][0]
        count = self.open_counts.get(pid, 0)
        self.open_counts[pid] = count + 1
        times = self.creation_times.get(pid, (100,))
        created = times[min(count, len(times) - 1)]
        return ProcessIdentity(pid, name, created, object())

    def process_is_running(self, identity):
        self._raise("process_is_running")
        count = self.running_counts.get(identity.pid, 0)
        self.running_counts[identity.pid] = count + 1
        states = self.running.get(identity.pid, (True,))
        return states[min(count, len(states) - 1)]

    def window_class(self, hwnd):
        self._raise("window_class")
        return self.class_names.get(hwnd)

    def close_process_identity(self, identity):
        self.closed.append(identity)


def windows_provider(api):
    adapter = next(item for item in build_adapters() if item.config.platform_id == "chatgpt")
    return WindowsDesktopDiscoveryProvider(api).discover(adapter.config)


def test_win32_provider_correlates_live_expected_process_and_window():
    api = FakeWin32Api(
        processes=((12, "ChatGPT.exe"),), windows=((99, 12, "ChatGPT"),),
        class_names={99: "Chrome_WidgetWin_1"},
    )
    scan = windows_provider(api)
    assert (scan.process_state, scan.window_state, scan.matching_pair) == (
        DiscoveryState.FOUND, DiscoveryState.FOUND, True
    )
    assert scan.executable_name == "ChatGPT.exe"
    assert scan.window_class == "Chrome_WidgetWin_1"
    assert api.closed and len(api.closed) == 2


def test_win32_provider_preserves_process_found_without_window():
    scan = windows_provider(FakeWin32Api(processes=((12, "ChatGPT.exe"),)))
    assert scan.process_state is DiscoveryState.FOUND
    assert scan.window_state is DiscoveryState.NOT_FOUND
    assert not scan.matching_pair


def test_win32_provider_marker_window_owned_by_other_process_is_not_match():
    scan = windows_provider(FakeWin32Api(
        processes=((12, "ChatGPT.exe"), (13, "other.exe")),
        windows=((99, 13, "ChatGPT"),),
    ))
    assert scan.process_state is DiscoveryState.FOUND
    # A marker in another program's title is not a Desktop window of ChatGPT.
    assert scan.window_state is DiscoveryState.NOT_FOUND
    assert not scan.matching_pair


def test_win32_provider_access_denied_is_indeterminate():
    denied = OSError("denied")
    denied.winerror = 5
    scan = windows_provider(FakeWin32Api(
        processes=((12, "ChatGPT.exe"),), windows=((99, 12, "ChatGPT"),),
        errors={"open_process_identity": denied},
    ))
    assert scan.process_state is DiscoveryState.INDETERMINATE
    assert scan.window_state is DiscoveryState.INDETERMINATE


def test_win32_provider_enumeration_error_is_error():
    error = OSError("enumeration failed")
    error.winerror = 123
    scan = windows_provider(FakeWin32Api(errors={"enumerate_processes": error}))
    assert scan.process_state is DiscoveryState.ERROR
    assert scan.window_state is DiscoveryState.NOT_FOUND


def test_win32_provider_process_enumeration_failure_still_resolves_window_owner():
    error = OSError("process snapshot unavailable")
    error.winerror = 123
    other_owner = windows_provider(FakeWin32Api(
        processes=((12, "other.exe"),), windows=((99, 12, "ChatGPT"),),
        errors={"enumerate_processes": error},
    ))
    assert other_owner.process_state is DiscoveryState.ERROR
    assert other_owner.window_state is DiscoveryState.NOT_FOUND
    assert not other_owner.matching_pair
    expected_owner = windows_provider(FakeWin32Api(
        processes=((12, "ChatGPT.exe"),), windows=((99, 12, "ChatGPT"),),
        errors={"enumerate_processes": error},
    ))
    # The owner is the expected executable, but the failed snapshot cannot
    # confirm the instance: inconclusive window, technical failure preserved.
    assert expected_owner.process_state is DiscoveryState.ERROR
    assert expected_owner.window_state is DiscoveryState.INDETERMINATE
    assert not expected_owner.matching_pair


def test_win32_provider_window_enumeration_error_preserves_process_result():
    error = OSError("window enumeration failed")
    error.winerror = 123
    scan = windows_provider(FakeWin32Api(
        processes=((12, "ChatGPT.exe"),), errors={"enumerate_windows": error},
    ))
    assert scan.process_state is DiscoveryState.FOUND
    assert scan.window_state is DiscoveryState.ERROR


def test_win32_provider_unexpected_executable_never_matches():
    scan = windows_provider(FakeWin32Api(
        processes=((12, "OtherAssistant.exe"),), windows=((99, 12, "ChatGPT"),),
    ))
    assert scan.process_state is DiscoveryState.NOT_FOUND
    assert scan.window_state is DiscoveryState.NOT_FOUND
    assert not scan.matching_pair


class PerPidFakeWin32Api(FakeWin32Api):
    """Fake with per-PID failures, to exercise multi-process aggregation."""

    def __init__(self, *args, open_errors=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.open_errors = open_errors or {}

    def open_process_identity(self, pid):
        if pid in self.open_errors:
            raise self.open_errors[pid]
        return super().open_process_identity(pid)


def _winerror(code):
    error = OSError("simulated Win32 failure")
    error.winerror = code
    return error


@pytest.mark.parametrize("order", [(12, 13), (13, 12)])
def test_win32_provider_process_state_does_not_depend_on_enumeration_order(order):
    # Electron apps run several processes with the same executable. A helper
    # that exits mid-scan must not erase the confirmed main instance.
    names = {12: "ChatGPT.exe", 13: "ChatGPT.exe"}
    api = FakeWin32Api(
        processes=tuple((pid, names[pid]) for pid in order),
        running={13: (False,)},
    )
    scan = windows_provider(api)
    assert scan.process_state is DiscoveryState.FOUND
    assert scan.window_state is DiscoveryState.NOT_FOUND


@pytest.mark.parametrize("order", [(13, 14), (14, 13)])
def test_win32_provider_process_error_is_not_masked_by_later_indeterminate(order):
    api = PerPidFakeWin32Api(
        processes=tuple((pid, "ChatGPT.exe") for pid in order),
        running={14: (False,)},
        open_errors={13: _winerror(123)},
    )
    scan = windows_provider(api)
    assert scan.process_state is DiscoveryState.ERROR


@pytest.mark.parametrize("order", [(12, 13), (13, 12)])
def test_win32_provider_confirmed_instance_survives_sibling_access_denied(order):
    api = PerPidFakeWin32Api(
        processes=tuple((pid, "ChatGPT.exe") for pid in order),
        windows=((99, 12, "ChatGPT"),),
        open_errors={13: _winerror(5)},
    )
    scan = windows_provider(api)
    assert (scan.process_state, scan.window_state, scan.matching_pair) == (
        DiscoveryState.FOUND, DiscoveryState.FOUND, True
    )


def test_win32_provider_browser_tab_title_is_not_desktop_window():
    adapter = next(item for item in build_adapters() if item.config.platform_id == "chatgpt")
    closed_app = FakeWin32Api(
        processes=((20, "chrome.exe"),), windows=((99, 20, "ChatGPT - Google Chrome"),),
    )
    observation = observe_desktop(adapter, WindowsDesktopDiscoveryProvider(closed_app))
    assert observation.discovery_state is DiscoveryState.NOT_FOUND
    assert observation.process_state is DiscoveryState.NOT_FOUND
    assert observation.window_state is DiscoveryState.NOT_FOUND
    tray_app = FakeWin32Api(
        processes=((12, "ChatGPT.exe"), (20, "chrome.exe")),
        windows=((99, 20, "ChatGPT - Google Chrome"),),
    )
    observation = observe_desktop(adapter, WindowsDesktopDiscoveryProvider(tray_app))
    assert observation.discovery_state is DiscoveryState.NOT_FOUND
    assert observation.process_state is DiscoveryState.FOUND
    assert observation.window_state is DiscoveryState.NOT_FOUND


def test_win32_provider_marker_window_with_unresolvable_owner_is_indeterminate():
    # e.g. an elevated program owns a marker-bearing window: its owner cannot
    # be ruled out, so absence must not be confirmed.
    api = PerPidFakeWin32Api(
        processes=((20, "elevated.exe"),), windows=((99, 20, "ChatGPT"),),
        open_errors={20: _winerror(5)},
    )
    scan = windows_provider(api)
    assert scan.process_state is DiscoveryState.NOT_FOUND
    assert scan.window_state is DiscoveryState.INDETERMINATE
    assert not scan.matching_pair


def test_win32_provider_process_exit_or_pid_reuse_during_correlation_is_indeterminate():
    api = FakeWin32Api(
        processes=((12, "ChatGPT.exe"),), windows=((99, 12, "ChatGPT"),),
        creation_times={12: (100, 200)},
    )
    scan = windows_provider(api)
    assert scan.process_state is DiscoveryState.FOUND
    assert scan.window_state is DiscoveryState.INDETERMINATE
    assert not scan.matching_pair


def test_win32_provider_process_exiting_during_snapshot_is_indeterminate():
    api = FakeWin32Api(
        processes=((12, "ChatGPT.exe"),), running={12: (False,)},
    )
    scan = windows_provider(api)
    assert scan.process_state is DiscoveryState.INDETERMINATE
    assert scan.window_state is DiscoveryState.NOT_FOUND


def test_win32_provider_enumerated_window_destroyed_before_inspection_is_indeterminate():
    api = FakeWin32Api(processes=((12, "ChatGPT.exe"),), windows=((99, 12, "ChatGPT"),))
    original = api.is_window
    api.is_window = lambda hwnd: False if hwnd == 99 else original(hwnd)
    scan = windows_provider(api)
    assert scan.window_state is DiscoveryState.INDETERMINATE


def test_win32_provider_empty_title_is_not_match_but_title_read_failure_is_indeterminate():
    empty = windows_provider(FakeWin32Api(
        processes=((12, "ChatGPT.exe"),), windows=((99, 12, ""),),
    ))
    assert empty.window_state is DiscoveryState.NOT_FOUND
    unreadable = windows_provider(FakeWin32Api(
        processes=((12, "ChatGPT.exe"),), windows=((99, 12, ""),),
        title_status={99: WindowTitleStatus.INDETERMINATE},
    ))
    assert unreadable.window_state is DiscoveryState.INDETERMINATE


def test_win32_provider_destroyed_window_during_scan_is_indeterminate():
    api = FakeWin32Api(processes=((12, "ChatGPT.exe"),), windows=((99, 12, "ChatGPT"),))
    original = api.read_window_title
    def close_after_title(hwnd):
        result = original(hwnd)
        api.titles.pop(hwnd)
        return result
    api.read_window_title = close_after_title
    scan = windows_provider(api)
    assert scan.window_state is DiscoveryState.INDETERMINATE
    assert not scan.matching_pair


def test_win32_provider_does_not_infer_optional_class_version_or_build():
    scan = windows_provider(FakeWin32Api(
        processes=((12, "ChatGPT.exe"),), windows=((99, 12, "ChatGPT"),),
    ))
    assert scan.matching_pair
    assert scan.window_class is None
    assert scan.application_version is None
    assert scan.application_build is None


def test_catalog_refresh_generation_prevents_older_scan_overwriting_newer_result():
    entered_old = Event()
    release_old = Event()
    calls = 0
    adapter = next(item for item in build_adapters() if item.config.platform_id == "chatgpt")

    class OrderedProvider:
        def discover(self, config):
            nonlocal calls
            calls += 1
            if calls == 1:
                entered_old.set()
                assert release_old.wait(3)
                return DesktopDiscoveryScan(DiscoveryState.NOT_FOUND, DiscoveryState.NOT_FOUND)
            return DesktopDiscoveryScan(
                DiscoveryState.FOUND, DiscoveryState.FOUND, True,
                executable_name=config.desktop_process_names[0],
            )

    service = IntelligenceCatalogService((adapter,), OrderedProvider())
    older_result = []
    older = Thread(target=lambda: older_result.extend(service.refresh_platform("chatgpt")))
    older.start()
    assert entered_old.wait(3)
    newer = Thread(target=lambda: service.refresh_platform("chatgpt"))
    newer.start()
    newer.join(3)
    assert not newer.is_alive()
    release_old.set()
    older.join(3)
    assert not older.is_alive()
    current = service.catalog.get("chatgpt").environments[Surface.DESKTOP]
    assert current.discovery_state is DiscoveryState.FOUND
    assert older_result[0] == current
