"""Shared, credential-free contracts for platform adapters."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Protocol

from pluribus.intelligences.models import DiscoveryState


class AvailabilityState(str, Enum):
    REGISTERED = "Cadastrada"
    AVAILABLE = "Disponível"
    NOT_FOUND = "Não localizada"
    AWAITING_CONFIGURATION = "Aguardando configuração"
    COMMUNICATION_ERROR = "Erro de comunicação"
    INDETERMINATE = "Identificação indeterminada"


@dataclass(frozen=True)
class PlatformConfig:
    platform_id: str
    display_name: str
    launch_url: str
    process_names: tuple[str, ...]
    title_markers: tuple[str, ...]
    integration_note: str
    desktop_process_names: tuple[str, ...] = ()
    desktop_title_markers: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for field_name in ("process_names", "title_markers", "desktop_process_names", "desktop_title_markers"):
            value = getattr(self, field_name)
            if type(value) not in (tuple, list) or any(type(item) is not str or not item.strip() for item in value):
                raise TypeError(f"{field_name} must be a tuple or list of non-empty strings")
            object.__setattr__(self, field_name, tuple(value))
        if len({name.casefold() for name in self.desktop_process_names}) != len(self.desktop_process_names):
            raise ValueError("desktop_process_names cannot contain duplicate executable names")
        if any("/" in name or "\\" in name for name in self.desktop_process_names):
            raise ValueError("desktop_process_names must contain executable basenames, not paths")


@dataclass(frozen=True)
class Availability:
    state: AvailabilityState
    detail: str
    matching_windows: int = 0


@dataclass(frozen=True)
class WindowMatch:
    process_name: str
    title: str


class WindowProvider(Protocol):
    def find_matches(self, process_names: tuple[str, ...], title_markers: tuple[str, ...]) -> tuple[WindowMatch, ...]: ...


class DesktopDiscoveryProvider(Protocol):
    """Read-only provider; its result contains no PID, HWND, or complete window title."""

    def discover(self, config: PlatformConfig) -> "DesktopDiscoveryScan": ...


@dataclass(frozen=True)
class DesktopDiscoveryScan:
    """Sanitized provider result used to assemble the public environment observation."""

    process_state: DiscoveryState
    window_state: DiscoveryState
    matching_pair: bool = False
    executable_name: str | None = None
    window_class: str | None = None
    application_version: str | None = None
    application_build: str | None = None
    error: str | None = None

    def __post_init__(self) -> None:
        if type(self.process_state) is not DiscoveryState or type(self.window_state) is not DiscoveryState:
            raise TypeError("Process and window results must use DiscoveryState")
        if type(self.matching_pair) is not bool:
            raise TypeError("matching_pair must be bool")
        for field_name in ("executable_name", "window_class", "application_version", "application_build", "error"):
            value = getattr(self, field_name)
            if value is not None and type(value) is not str:
                raise TypeError(f"{field_name} must be plain text or None")
        if self.executable_name is not None and (
            "/" in self.executable_name or "\\" in self.executable_name
        ):
            raise ValueError("Executable metadata must contain only a basename")


class IntelligenceAdapter(Protocol):
    config: PlatformConfig

    def check_availability(self) -> Availability: ...


class PlatformAdapter:
    """Common non-network adapter behavior; performs discovery only on request."""

    def __init__(self, config: PlatformConfig, window_provider: WindowProvider) -> None:
        self.config = config
        self.window_provider = window_provider

    def check_availability(self) -> Availability:
        if not self.config.launch_url.startswith("https://"):
            return Availability(AvailabilityState.AWAITING_CONFIGURATION, "Configure um endereço HTTPS para abrir a plataforma.")
        try:
            # Transitional legacy API: it is desktop-only. Browser process
            # names from the old generic profile must never imply Desktop.
            if not self.config.desktop_process_names or not self.config.desktop_title_markers:
                return Availability(AvailabilityState.INDETERMINATE, "Perfil Desktop não configurado; Web não foi consultado.")
            matches = self.window_provider.find_matches(
                self.config.desktop_process_names, self.config.desktop_title_markers
            )
        except Exception as error:
            if isinstance(error, OSError) and getattr(error, "winerror", None) in (5, 6, 87, 299, 1400):
                return Availability(AvailabilityState.INDETERMINATE, "Acesso local insuficiente para concluir a identificação.")
            return Availability(AvailabilityState.COMMUNICATION_ERROR, f"A enumeração local de janelas falhou ({type(error).__name__}).")
        if matches:
            process = ", ".join(sorted({match.process_name for match in matches}))
            return Availability(
                AvailabilityState.AVAILABLE,
                f"{len(matches)} janela(s) correspondente(s) detectada(s) ({process}); sessão não verificada.",
                len(matches),
            )
        return Availability(AvailabilityState.NOT_FOUND, "Nenhuma janela ou processo correspondente foi localizado.")
