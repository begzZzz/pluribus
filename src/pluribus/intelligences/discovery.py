"""Read-only surface discovery orchestration; no capability evaluation occurs here."""

from __future__ import annotations

import re

from pluribus.intelligences.contracts import DesktopDiscoveryProvider, DesktopDiscoveryScan, IntelligenceAdapter
from pluribus.intelligences.models import (
    DiscoveryState, EnvironmentObservation, EnvironmentState, EvidenceState, Surface, utc_now,
)
from pluribus.intelligences.windows import WindowsDesktopDiscoveryProvider


def observe_desktop(
    adapter: IntelligenceAdapter,
    provider: DesktopDiscoveryProvider | None = None,
) -> EnvironmentObservation:
    """Discover the adapter's configured Desktop identity and return sanitized metadata."""
    try:
        scan = (provider or WindowsDesktopDiscoveryProvider()).discover(adapter.config)
    except OSError as error:
        state = DiscoveryState.INDETERMINATE if getattr(error, "winerror", None) == 5 else DiscoveryState.ERROR
        scan = DesktopDiscoveryScan(
            process_state=state,
            window_state=state,
            error=type(error).__name__,
        )
    except Exception as error:
        scan = DesktopDiscoveryScan(
            process_state=DiscoveryState.ERROR,
            window_state=DiscoveryState.ERROR,
            error=type(error).__name__,
        )
    return _observation_from_scan(adapter, scan)


def _observation_from_scan(adapter: IntelligenceAdapter, scan: DesktopDiscoveryScan) -> EnvironmentObservation:
    if type(scan) is not DesktopDiscoveryScan:
        raise TypeError("Desktop discovery provider must return an exact DesktopDiscoveryScan")
    allowed_executables = {name.casefold() for name in adapter.config.desktop_process_names}
    executable = scan.executable_name
    executable_is_allowed = (
        type(executable) is str
        and executable.casefold() in allowed_executables
        and "/" not in executable
        and "\\" not in executable
    )
    matching_pair = (
        scan.matching_pair is True
        and scan.process_state is DiscoveryState.FOUND
        and scan.window_state is DiscoveryState.FOUND
        and executable_is_allowed
    )
    process_state = scan.process_state
    window_state = scan.window_state
    invalid_claimed_pair = scan.matching_pair and not matching_pair
    if invalid_claimed_pair:
        # A provider claimed a pair that failed the explicit adapter profile.
        # Represent the contract violation as a technical failure, not a match.
        process_state = DiscoveryState.ERROR
        window_state = DiscoveryState.ERROR
    if matching_pair:
        state = DiscoveryState.FOUND
    elif DiscoveryState.ERROR in (process_state, window_state):
        state = DiscoveryState.ERROR
    elif DiscoveryState.INDETERMINATE in (process_state, window_state):
        state = DiscoveryState.INDETERMINATE
    elif type(process_state) is not DiscoveryState or type(window_state) is not DiscoveryState:
        state = DiscoveryState.ERROR
    else:
        state = DiscoveryState.NOT_FOUND

    evidence = {
        DiscoveryState.FOUND: "Processo e janela Desktop correspondentes detectados; autenticação e conteúdo não consultados.",
        DiscoveryState.NOT_FOUND: "Consulta Desktop concluída sem par de processo e janela correspondente.",
        DiscoveryState.INDETERMINATE: "Identificação Desktop inconclusiva por acesso restrito ou alteração durante a consulta.",
        DiscoveryState.ERROR: "Falha técnica durante a consulta Desktop.",
    }[state]
    process_runtime = (
        EnvironmentState.RUNNING
        if process_state is DiscoveryState.FOUND
        else EnvironmentState.UNKNOWN
    )
    window_evidence = (
        EvidenceState.YES if matching_pair
        else EvidenceState.NO if state is DiscoveryState.NOT_FOUND and window_state is DiscoveryState.NOT_FOUND
        else EvidenceState.UNKNOWN
    )
    integration = {
        DiscoveryState.FOUND: EnvironmentState.WINDOW_DETECTED,
        DiscoveryState.NOT_FOUND: EnvironmentState.UNKNOWN,
        DiscoveryState.INDETERMINATE: EnvironmentState.UNKNOWN,
        DiscoveryState.ERROR: EnvironmentState.ERROR,
    }[state]
    safe_executable = executable if matching_pair and executable_is_allowed else None
    safe_class = _safe_technical_identifier(scan.window_class) if matching_pair else None
    safe_version = _safe_technical_identifier(scan.application_version)
    safe_build = _safe_technical_identifier(scan.application_build)
    safe_error = "ProviderError" if invalid_claimed_pair else (
        scan.error if type(scan.error) is str and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.]{0,63}", scan.error)
        else "ProviderError" if scan.error is not None else None
    )
    return EnvironmentObservation(
        surface=Surface.DESKTOP,
        installed=EvidenceState.UNKNOWN,
        runtime=process_runtime,
        window=window_evidence,
        authentication=EnvironmentState.UNKNOWN,
        integration=integration,
        version=safe_version,
        checked_at=utc_now(),
        evidence=evidence,
        error=safe_error,
        discovery_state=state,
        process_state=process_state,
        window_state=window_state,
        executable_name=safe_executable,
        window_class=safe_class,
        application_build=safe_build,
    )


def _safe_technical_identifier(value: str | None) -> str | None:
    if type(value) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}", value):
        return value
    return None


def probe_desktop(
    adapter: IntelligenceAdapter,
    provider: DesktopDiscoveryProvider | None = None,
) -> EnvironmentObservation:
    """Backward-compatible name for the read-only Desktop observation."""
    return observe_desktop(adapter, provider)


def unverified_web_observation() -> EnvironmentObservation:
    """Web remains explicitly uninspected; no browser profile or page is queried."""
    return EnvironmentObservation(
        surface=Surface.WEB,
        surface_available=EvidenceState.UNKNOWN,
        installed=EvidenceState.UNKNOWN,
        runtime=EnvironmentState.UNKNOWN,
        authentication=EnvironmentState.UNKNOWN,
        integration=EnvironmentState.UNKNOWN,
        browser=None,
        controlled_context=EvidenceState.UNKNOWN,
        evidence="Web surface is cataloged only; no browser, login, profile, session, or page was inspected.",
    )
