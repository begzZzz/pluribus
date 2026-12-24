from dataclasses import FrozenInstanceError
from datetime import date

import pytest

from pluribus.intelligences import build_adapters
from pluribus.intelligences.mechanisms import (
    MECHANISM_ASSESSMENTS, IntegrationMechanism, MechanismAssessment, MechanismStatus, ProductTier,
    SourceConfidence, assessment, mechanisms_for,
)
from pluribus.intelligences.service import IntelligenceCatalogService

PLATFORMS = tuple(adapter.config.platform_id for adapter in build_adapters())


def _make(**overrides):
    values = dict(platform_id="x", mechanism=IntegrationMechanism.ASSISTED,
                  status=MechanismStatus.PERMITTED, tier=ProductTier.CORE,
                  confidence=SourceConfidence.OFFICIAL, researched_on=date(2026, 12, 19), note="nota")
    values.update(overrides)
    return MechanismAssessment(**values)


def test_every_platform_has_every_mechanism_assessed():
    for platform_id in PLATFORMS:
        for mechanism in IntegrationMechanism:
            assert (platform_id, mechanism) in MECHANISM_ASSESSMENTS


def test_ui_automation_is_never_usable():
    for platform_id in PLATFORMS:
        assert not assessment(platform_id, IntegrationMechanism.UI_AUTOMATION).usable
    with pytest.raises(ValueError):
        _make(mechanism=IntegrationMechanism.UI_AUTOMATION)


def test_assisted_mode_is_core_for_every_platform():
    for platform_id in PLATFORMS:
        item = assessment(platform_id, IntegrationMechanism.ASSISTED)
        assert item.usable and item.tier is ProductTier.CORE


def test_official_api_is_only_ever_premium():
    for platform_id in PLATFORMS:
        item = assessment(platform_id, IntegrationMechanism.OFFICIAL_API)
        assert item.tier in (ProductTier.PREMIUM, ProductTier.NONE)
    with pytest.raises(ValueError):
        _make(mechanism=IntegrationMechanism.OFFICIAL_API, tier=ProductTier.CORE)


def test_core_tier_works_without_api():
    for platform_id in PLATFORMS:
        core = mechanisms_for(platform_id, ProductTier.CORE)
        assert core, platform_id
        assert all(item.mechanism is not IntegrationMechanism.OFFICIAL_API for item in core)


def test_local_mcp_is_core_only_where_documented():
    usable = {p for p in PLATFORMS if assessment(p, IntegrationMechanism.LOCAL_MCP).usable}
    assert usable == {"claude"}


def test_unknown_and_unresearched_mechanisms_are_fail_closed():
    assert not assessment("muse", IntegrationMechanism.LOCAL_MCP).usable
    unresearched = assessment("deepseek", IntegrationMechanism.ASSISTED)
    assert unresearched.status is MechanismStatus.UNKNOWN and not unresearched.usable
    assert mechanisms_for("deepseek") == ()


@pytest.mark.parametrize("overrides", [
    dict(status=MechanismStatus.PERMITTED_WITH_CONDITIONS),             # no conditions
    dict(status=MechanismStatus.PROHIBITED),                            # unusable but tiered
    dict(tier=ProductTier.NONE),                                        # usable but not tiered
    dict(confidence=SourceConfidence.UNCONFIRMED),                      # usable on unconfirmed source
    dict(note="  "),
    dict(conditions=["lista"]),
    dict(status="permitted"),
])
def test_incoherent_assessments_are_rejected(overrides):
    with pytest.raises((TypeError, ValueError)):
        _make(**overrides)


def test_assessments_are_immutable():
    item = assessment("claude", IntegrationMechanism.LOCAL_MCP)
    with pytest.raises(FrozenInstanceError):
        item.status = MechanismStatus.PROHIBITED
    with pytest.raises(TypeError):
        MECHANISM_ASSESSMENTS[("claude", IntegrationMechanism.UI_AUTOMATION)] = item


def test_mechanism_map_does_not_touch_capabilities_or_authorization():
    service = IntelligenceCatalogService(desktop_discovery_provider=None)
    before = {record.platform_id: record.capabilities for record in service.catalog.all()}
    for platform_id in PLATFORMS:
        mechanisms_for(platform_id)
        for mechanism in IntegrationMechanism:
            assessment(platform_id, mechanism)
    after = {record.platform_id: record.capabilities for record in service.catalog.all()}
    assert before == after
