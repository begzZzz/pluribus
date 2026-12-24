"""Application service for the platform inventory, isolated from Qt widgets."""

from __future__ import annotations

from pluribus.intelligences.catalog import PlatformCatalog, build_platform_catalog
from pluribus.intelligences.contracts import DesktopDiscoveryProvider, IntelligenceAdapter
from pluribus.intelligences.discovery import observe_desktop, unverified_web_observation
from pluribus.intelligences.models import EnvironmentObservation, Surface
from pluribus.intelligences.policies import PolicyGate
from pluribus.intelligences.windows import WindowsDesktopDiscoveryProvider


class IntelligenceCatalogService:
    def __init__(self, adapters: tuple[IntelligenceAdapter, ...] | None = None,
                 desktop_discovery_provider: DesktopDiscoveryProvider | None = None) -> None:
        self.catalog = build_platform_catalog(adapters)
        self.policy_gate = PolicyGate(self.catalog)
        self.desktop_discovery_provider = desktop_discovery_provider or WindowsDesktopDiscoveryProvider()

    def refresh(self) -> tuple[EnvironmentObservation, ...]:
        generation = self.catalog.begin_environment_refresh()
        observations = []
        for record in self.catalog.all():
            desktop = observe_desktop(record.adapter, self.desktop_discovery_provider)
            applied = self.catalog.update_environment(record.platform_id, desktop, generation)
            web = unverified_web_observation()
            web_applied = self.catalog.update_environment(record.platform_id, web, generation)
            current = self.catalog.get(record.platform_id).environments
            observations.extend((desktop if applied else current[desktop.surface],
                                 web if web_applied else current[web.surface]))
        return tuple(observations)

    def refresh_platform(self, platform_id: str) -> tuple[EnvironmentObservation, EnvironmentObservation]:
        generation = self.catalog.begin_environment_refresh()
        record = self.catalog.get(platform_id)
        desktop = observe_desktop(record.adapter, self.desktop_discovery_provider)
        web = unverified_web_observation()
        desktop_applied = self.catalog.update_environment(platform_id, desktop, generation)
        web_applied = self.catalog.update_environment(platform_id, web, generation)
        current = self.catalog.get(platform_id).environments
        return (desktop if desktop_applied else current[desktop.surface],
                web if web_applied else current[web.surface])
