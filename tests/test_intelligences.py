import pytest

from pluribus.intelligences import build_adapters
from pluribus.intelligences.contracts import (
    AvailabilityState, PlatformAdapter, PlatformConfig, WindowMatch,
)


class FakeWindows:
    def __init__(self, matches=(), error=None):
        self.matches = matches
        self.error = error
        self.calls = []

    def find_matches(self, process_names, title_markers):
        self.calls.append((process_names, title_markers))
        if self.error:
            raise self.error
        process_names = {name.casefold() for name in process_names}
        title_markers = tuple(marker.casefold() for marker in title_markers)
        return tuple(
            match for match in self.matches
            if match.process_name.casefold() in process_names
            and any(marker in match.title.casefold() for marker in title_markers)
        )


@pytest.mark.parametrize("adapter_index,platform_id", enumerate(("chatgpt", "gemini", "claude", "muse")))
def test_registry_has_independent_configured_adapters(adapter_index, platform_id):
    adapters = build_adapters(FakeWindows())
    assert len(adapters) == 4
    assert adapters[adapter_index].config.platform_id == platform_id
    assert adapters[adapter_index].config.launch_url.startswith("https://")
    assert adapters[adapter_index].config.process_names
    assert adapters[adapter_index].config.title_markers
    assert all(adapters[adapter_index] is not item for item in adapters[:adapter_index])


def test_window_detection_marks_available_without_claiming_connection():
    # The legacy adapter API is Desktop-only; browser windows are Web context.
    provider = FakeWindows([WindowMatch("ChatGPT.exe", "ChatGPT")])
    adapter = build_adapters(provider)[0]
    state = adapter.check_availability()
    assert state.state is AvailabilityState.AVAILABLE
    assert state.matching_windows == 1
    assert "sessão não verificada" in state.detail
    assert len(provider.calls) == 1


def test_successful_probe_without_matching_window_is_not_found():
    adapter = build_adapters(FakeWindows())[1]
    state = adapter.check_availability()
    assert state.state is AvailabilityState.NOT_FOUND
    assert "Nenhuma janela" in state.detail


def test_invalid_launch_configuration_waits_for_configuration():
    provider = FakeWindows(error=AssertionError("must not probe"))
    adapter = PlatformAdapter(
        PlatformConfig("x", "X", "", (), (), "test"), provider
    )
    assert adapter.check_availability().state is AvailabilityState.AWAITING_CONFIGURATION
    assert provider.calls == []


def test_native_discovery_failure_is_reported_as_communication_error():
    adapter = build_adapters(FakeWindows(error=OSError("enumeration failed")))[2]
    state = adapter.check_availability()
    assert state.state is AvailabilityState.COMMUNICATION_ERROR
    assert "OSError" in state.detail


def test_legacy_desktop_check_does_not_pass_browser_names_to_provider():
    provider = FakeWindows([WindowMatch("chrome.exe", "ChatGPT")])
    state = build_adapters(provider)[0].check_availability()
    assert state.state is AvailabilityState.NOT_FOUND
    assert provider.calls == [(('ChatGPT.exe',), ('chatgpt',))]


def test_legacy_access_denied_is_indeterminate_not_absence():
    error = OSError("access denied")
    error.winerror = 5
    state = build_adapters(FakeWindows(error=error))[0].check_availability()
    assert state.state is AvailabilityState.INDETERMINATE


def test_platform_config_has_no_credential_fields():
    config = build_adapters(FakeWindows())[0].config
    assert "password" not in vars(config)
    assert "token" not in vars(config)


def test_muse_root_process_and_main_window_title_are_required():
    provider = FakeWindows([WindowMatch("Muse.Root.exe", "Muse")])
    adapter = build_adapters(provider)[3]
    state = adapter.check_availability()
    assert state.state is AvailabilityState.AVAILABLE
    assert provider.calls == [(('Muse.Root.exe',), ('muse',))]


def test_muse_root_without_matching_window_is_not_available():
    provider = FakeWindows([WindowMatch("Muse.Root.exe", "Settings")])
    state = build_adapters(provider)[3].check_availability()
    assert state.state is AvailabilityState.NOT_FOUND


def test_muse_webview2_alone_is_not_identified():
    provider = FakeWindows([WindowMatch("msedgewebview2.exe", "Muse")])
    state = build_adapters(provider)[3].check_availability()
    assert state.state is AvailabilityState.NOT_FOUND


def test_other_application_cannot_be_misidentified_as_muse():
    provider = FakeWindows([WindowMatch("chrome.exe", "Muse")])
    state = build_adapters(provider)[3].check_availability()
    assert state.state is AvailabilityState.NOT_FOUND


def test_muse_root_title_matching_is_case_insensitive():
    provider = FakeWindows([WindowMatch("Muse.Root.exe", "mUSE")])
    state = build_adapters(provider)[3].check_availability()
    assert state.state is AvailabilityState.AVAILABLE
