"""Presentation layer for the home screen (reference 02), free of Qt.

ViewModels turn services into the exact texts and states the screen shows.
Rule (fail-closed in the UI): nothing claims a state that was not verified.
A platform card says "Aberto" when the Desktop app was found; it never says
connected, logged in, online or synchronized.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePath

from pluribus.intelligences.mechanisms import IntegrationMechanism, ProductTier, mechanisms_for
from pluribus.intelligences.models import DiscoveryState, EnvironmentObservation, PlatformRecord, Surface
from pluribus.memory import MemoryService
from pluribus.memory.pending import Reviewed, pending_items

BRAND = "PLURIBUS"
TAGLINE = "Seu ecossistema de inteligência"
MAX_AREAS = 6
MAX_INBOX_ITEMS = 5


class Tone:
    OK = "ok"
    NEUTRAL = "neutral"
    WARNING = "warning"
    ERROR = "error"


@dataclass(frozen=True)
class NavItemVM:
    key: str
    label: str
    enabled: bool
    hint: str = ""


@dataclass(frozen=True)
class PlatformCardVM:
    platform_id: str
    name: str
    state_label: str
    tone: str
    detail: str
    paths: tuple[str, ...]


@dataclass(frozen=True)
class MemoryCardVM:
    configured: bool
    title: str
    status_label: str
    tone: str
    location: str
    document_count: int
    area_count: int


@dataclass(frozen=True)
class InboxVM:
    available: bool
    total: int
    items: tuple[str, ...]
    empty_text: str
    paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class HomeViewModel:
    brand: str
    tagline: str
    nav: tuple[NavItemVM, ...]
    areas: tuple[str, ...]
    areas_overflow: int
    platforms: tuple[PlatformCardVM, ...]
    memory: MemoryCardVM
    inbox: InboxVM
    first_run: bool


_DISCOVERY_TEXT = {
    DiscoveryState.FOUND: ("Aberto", Tone.OK, "App desktop aberto · login não verificado"),
    DiscoveryState.NOT_FOUND: ("Não está aberto", Tone.NEUTRAL, "App desktop não está aberto"),
    DiscoveryState.INDETERMINATE: ("Inconclusivo", Tone.WARNING, "Não foi possível confirmar o app desktop"),
    DiscoveryState.ERROR: ("Erro na verificação", Tone.ERROR, "Falha técnica ao verificar o app desktop"),
}
_NOT_CHECKED = ("Não verificado", Tone.NEUTRAL, "Ainda não verificado")
_MECHANISM_LABEL = {
    IntegrationMechanism.ASSISTED: "Modo assistido",
    IntegrationMechanism.LOCAL_MCP: "Extensão do Claude Desktop",
    IntegrationMechanism.REMOTE_MCP: "MCP remoto",
    IntegrationMechanism.OFFICIAL_API: "API",
}

NAV_ITEMS = (
    NavItemVM("home", "Início", True),
    NavItemVM("flow", "Demandas", True),
    NavItemVM("integrate", "Integrar IAs", True),
    NavItemVM("intelligences", "Inteligências", True),
    NavItemVM("memory", "Cérebro", True),
    NavItemVM("settings", "Configurações", True),
)


def _local_time(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone().strftime("%H:%M")


def platform_card(record: PlatformRecord) -> PlatformCardVM:
    desktop = record.environments.get(Surface.DESKTOP)
    state = desktop.discovery_state if isinstance(desktop, EnvironmentObservation) else None
    label, tone, detail = _DISCOVERY_TEXT.get(state, _NOT_CHECKED)
    checked = _local_time(desktop.checked_at) if isinstance(desktop, EnvironmentObservation) else None
    if checked:
        detail = f"{detail} · verificado às {checked}"
    paths = tuple(_MECHANISM_LABEL[item.mechanism]
                  for item in mechanisms_for(record.platform_id, ProductTier.CORE))
    return PlatformCardVM(record.platform_id, record.display_name, label, tone, detail, paths)


def memory_card(memory: MemoryService) -> MemoryCardVM:
    if not memory.configured:
        return MemoryCardVM(False, "Memória Central", "Nenhuma pasta escolhida", Tone.WARNING,
                            "Escolha a pasta da sua memória para começar.", 0, 0)
    status = memory.status()
    location = PurePath(str(memory.root)).name or str(memory.root)
    if not status.root_exists:
        return MemoryCardVM(True, "Memória Central", "Pasta não encontrada", Tone.ERROR, location, 0, 0)
    areas = memory.areas()
    if status.recognized:
        label, tone = "Disponível", Tone.OK
    else:
        label, tone = "Estrutura incompleta", Tone.WARNING
    return MemoryCardVM(True, "Memória Central", label, tone, location, status.document_count, len(areas))


def inbox_view(memory: MemoryService, reviewed: Reviewed | None = None) -> InboxVM:
    if not memory.configured or not memory.status().root_exists:
        return InboxVM(False, 0, (), "Disponível depois de escolher a memória.")
    found = pending_items(memory, reviewed)
    shown = found[:MAX_INBOX_ITEMS]
    return InboxVM(True, len(found), tuple(item.title for item in shown), "Nenhuma pendência na Inbox.",
                   tuple(item.path for item in shown))


def build_home_view_model(records: tuple[PlatformRecord, ...], memory: MemoryService,
                          reviewed: Reviewed | None = None) -> HomeViewModel:
    configured = memory.configured and memory.status().root_exists
    area_names = tuple(area.label for area in memory.areas()) if configured else ()
    platforms = tuple(platform_card(record) for record in records)
    return HomeViewModel(
        brand=BRAND,
        tagline=TAGLINE,
        nav=NAV_ITEMS,
        areas=area_names[:MAX_AREAS],
        areas_overflow=max(0, len(area_names) - MAX_AREAS),
        platforms=platforms,
        memory=memory_card(memory),
        inbox=inbox_view(memory, reviewed),
        first_run=not memory.configured,
    )
