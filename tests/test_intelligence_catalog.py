import os
from dataclasses import FrozenInstanceError, dataclass, field, fields, replace
from datetime import datetime, timedelta, timezone
from threading import Barrier, Event, RLock, Thread, current_thread

import pytest

from pluribus.intelligences.catalog import (
    COMMON_CAPABILITY_DEFINITIONS, PLATFORM_CAPABILITY_DEFINITIONS,
    ClockIntegrityError, PlatformCatalog, _AuthorizationSnapshot, _SnapshotLifecycle,
    PlatformRecord,
    build_platform_catalog,
)
from pluribus.intelligences.discovery import observe_desktop, probe_desktop
from pluribus.intelligences.models import (
    AccessMechanism, AuthorizationState, Capability, CapabilityDefinition, CapabilityState, ClockReading,
    DiscoveryState, EnvironmentObservation, EnvironmentState, EvidenceInvalidationReason, EvidencePurpose,
    EvidenceRecord, EvidenceSource, EvidenceSummary,
    EvidenceState, Surface, TechnicalAccessState, UserAvailabilityState,
)
from pluribus.intelligences.policies import PolicyClass, PolicyGate
from pluribus.intelligences.contracts import DesktopDiscoveryScan, PlatformConfig, PlatformAdapter, WindowMatch
from pluribus.intelligences import build_adapters


class FakeWindows:
    def __init__(self, matches=(), error=None):
        self.matches = tuple(matches)
        self.error = error

    def find_matches(self, process_names, title_markers):
        if self.error:
            raise self.error
        names = {name.casefold() for name in process_names}
        markers = tuple(marker.casefold() for marker in title_markers)
        return tuple(
            match for match in self.matches
            if match.process_name.casefold() in names
            and (not markers or any(marker in match.title.casefold() for marker in markers))
        )

    def discover(self, config):
        if self.error:
            raise self.error
        names = {name.casefold() for name in config.desktop_process_names}
        markers = tuple(marker.casefold() for marker in config.desktop_title_markers)
        process_names = {item.process_name.casefold() for item in self.matches}
        process_found = bool(names & process_names)
        window_found = any(any(marker in item.title.casefold() for marker in markers) for item in self.matches)
        pair = next((item for item in self.matches
                     if item.process_name.casefold() in names
                     and any(marker in item.title.casefold() for marker in markers)), None)
        return DesktopDiscoveryScan(
            process_state=DiscoveryState.FOUND if process_found else DiscoveryState.NOT_FOUND,
            window_state=DiscoveryState.FOUND if window_found else DiscoveryState.NOT_FOUND,
            matching_pair=pair is not None,
            executable_name=pair.process_name if pair else None,
            window_class=None,
        )


def adapter(platform_id, matches=(), error=None):
    native_names = {
        "chatgpt": "ChatGPT.exe", "gemini": "Gemini.exe",
        "claude": "Claude.exe", "muse": "Muse.Root.exe",
    }
    return PlatformAdapter(
        PlatformConfig(platform_id, platform_id.title(), f"https://{platform_id}.example",
                       (native_names.get(platform_id, f"{platform_id}.exe"),), (platform_id,), "discovery only",
                       desktop_process_names=(native_names.get(platform_id, f"{platform_id}.exe"),),
                       desktop_title_markers=(platform_id,)),
        FakeWindows(matches, error),
    )


def test_catalog_registers_four_platforms_and_two_independent_surfaces():
    catalog = build_platform_catalog(build_adapters(FakeWindows()))
    assert [record.platform_id for record in catalog.all()] == ["chatgpt", "gemini", "claude", "muse"]
    for record in catalog.all():
        assert record.adapter.config.platform_id == record.platform_id
        assert record.environments == {}
        expected = (len(COMMON_CAPABILITY_DEFINITIONS) + len(PLATFORM_CAPABILITY_DEFINITIONS[record.platform_id])) * 2
        assert len(record.capabilities) == expected
        assert {item.surface for item in record.capabilities} == {Surface.DESKTOP, Surface.WEB}
        assert all(item.state is CapabilityState.PROPOSED for item in record.capabilities)


def test_platform_specific_capability_sets_are_not_identical_or_operationally_validated():
    catalog = build_platform_catalog(build_adapters(FakeWindows()))
    ids = {record.platform_id: {cap.capability_id for cap in record.capabilities} for record in catalog.all()}
    assert "codex" in ids["chatgpt"] and "codex" not in ids["claude"]
    assert "cowork" in ids["claude"] and "cowork" not in ids["gemini"]
    assert "workspace_extensions" in ids["gemini"] and "workspace_extensions" not in ids["muse"]
    assert "persistent_context" in ids["muse"] and "persistent_context" not in ids["chatgpt"]
    assert all(cap.technical_access is TechnicalAccessState.PROPOSED
               for record in catalog.all() for cap in record.capabilities)


def test_catalog_can_extend_without_changing_core_registry():
    catalog = PlatformCatalog()
    extra = adapter("new-platform")
    catalog.register(PlatformRecord("new-platform", "New Platform", extra))
    assert catalog.get("new-platform").display_name == "New Platform"
    with pytest.raises(ValueError):
        catalog.register(PlatformRecord("new-platform", "duplicate", extra))


def test_platform_registration_cannot_smuggle_capabilities_around_catalog_validation():
    catalog = PlatformCatalog()
    extra = adapter("new-platform")
    untrusted = Capability("read", "new-platform", Surface.WEB, "Read", CapabilityState.VERIFIED)
    with pytest.raises(ValueError, match="without capabilities"):
        catalog.register(PlatformRecord("new-platform", "New Platform", extra, capabilities=(untrusted,)))


def test_platform_specific_capability_definitions_are_independent():
    catalog = PlatformCatalog()
    catalog.register(PlatformRecord("claude", "Claude", adapter("claude")))
    definition = CapabilityDefinition("claude.cowork", "claude", "Cowork", "1.2", "task_execution")
    catalog.register_definition(definition)
    assert catalog.get_definition("claude", "claude.cowork") == definition
    assert catalog.definitions_for("claude") == (definition,)
    with pytest.raises(KeyError):
        catalog.get_definition("gemini", "claude.cowork")


def test_legacy_capability_catalog_migration_does_not_invent_validation():
    catalog = build_platform_catalog(build_adapters(FakeWindows()))
    for record in catalog.all():
        for assessment in record.capabilities:
            assert assessment.user_availability is UserAvailabilityState.UNKNOWN
            assert assessment.authorization is AuthorizationState.UNKNOWN
            assert assessment.evidence_records == ()
            assert assessment.technical_access is not TechnicalAccessState.VERIFIED


def test_environment_discovery_never_infers_authentication_or_install_state():
    app = adapter("chatgpt", [WindowMatch("chatgpt.exe", "ChatGPT")])
    observed = probe_desktop(app, app.window_provider)
    assert observed.installed is EvidenceState.UNKNOWN
    assert observed.runtime is EnvironmentState.RUNNING
    assert observed.window is EvidenceState.YES
    assert observed.integration is EnvironmentState.WINDOW_DETECTED
    assert observed.authentication is EnvironmentState.UNKNOWN
    assert observed.checked_at is not None
    assert observed.discovery_state is DiscoveryState.FOUND


def test_no_window_does_not_claim_not_installed_or_not_running():
    app = adapter("gemini")
    observed = probe_desktop(app, app.window_provider)
    assert observed.window is EvidenceState.NO
    assert observed.installed is EvidenceState.UNKNOWN
    assert observed.runtime is EnvironmentState.UNKNOWN
    assert observed.authentication is EnvironmentState.UNKNOWN
    assert observed.discovery_state is DiscoveryState.NOT_FOUND


def test_browser_window_cannot_be_mislabeled_as_desktop_app():
    browser_window = WindowMatch("chrome.exe", "ChatGPT - browser")
    app = adapter("chatgpt", [browser_window])
    observed = probe_desktop(app, app.window_provider)
    assert observed.window is EvidenceState.UNKNOWN
    assert observed.runtime is EnvironmentState.UNKNOWN
    assert observed.discovery_state is DiscoveryState.NOT_FOUND
    assert observed.process_state is DiscoveryState.NOT_FOUND
    assert observed.window_state is DiscoveryState.FOUND


def test_verified_installation_and_nonrunning_state_are_independent_fields():
    observed = EnvironmentObservation(
        Surface.DESKTOP, installed=EvidenceState.YES,
        runtime=EnvironmentState.NOT_RUNNING, window=EvidenceState.NO,
        checked_at=datetime.now(timezone.utc),
    )
    assert observed.installed is EvidenceState.YES
    assert observed.runtime is EnvironmentState.NOT_RUNNING
    assert observed.window is EvidenceState.NO


def test_discovery_failure_is_recorded_as_error():
    app = adapter("claude", error=OSError("probe failed"))
    observed = observe_desktop(app, app.window_provider)
    assert observed.discovery_state is DiscoveryState.ERROR
    assert observed.runtime is EnvironmentState.UNKNOWN
    assert observed.integration is EnvironmentState.ERROR
    assert "OSError" in observed.error


def test_running_desktop_process_is_distinguished_from_matching_window():
    app = adapter("muse")
    scan = DesktopDiscoveryScan(
        process_state=DiscoveryState.FOUND, window_state=DiscoveryState.NOT_FOUND,
    )
    provider = type("Provider", (), {"discover": lambda self, _config: scan})()
    observed = observe_desktop(app, provider)
    assert observed.discovery_state is DiscoveryState.NOT_FOUND
    assert observed.process_state is DiscoveryState.FOUND
    assert observed.window_state is DiscoveryState.NOT_FOUND
    assert observed.runtime is EnvironmentState.RUNNING
    assert observed.installed is EvidenceState.UNKNOWN


def test_capability_must_be_explicitly_validated_before_policy_allows_operation():
    gate = PolicyGate()
    cap = Capability("conversation", "chatgpt", Surface.DESKTOP, "Chat", CapabilityState.PROPOSED)
    assert gate.classify([cap]) is PolicyClass.CLARIFICATION_REQUIRED
    not_implemented = Capability("send", "chatgpt", Surface.DESKTOP, "Send", CapabilityState.NOT_IMPLEMENTED)
    assert gate.classify([not_implemented]) is PolicyClass.TECHNICALLY_UNAVAILABLE
    catalog, verified = ready_catalog()
    gate = PolicyGate(catalog)
    assert gate.classify([verified]) is PolicyClass.HUMAN_APPROVAL
    assert gate.classify([verified], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.ALLOWED_VALIDATED


class FrozenClock:
    def __init__(self, current, monotonic=100.0):
        self.current = current
        self.monotonic = monotonic

    def __call__(self):
        return ClockReading(self.current, self.monotonic)

    def set(self, *, current=None, monotonic=None):
        if current is not None:
            self.current = current
        if monotonic is not None:
            self.monotonic = monotonic


def verified_assessment(valid_until=None, surface=Surface.WEB, now=None, validity_by_purpose=None):
    now = now or datetime.now(timezone.utc)
    expiry = valid_until or now + timedelta(hours=1)
    checked_at = min(now, expiry - timedelta(seconds=1))
    context = dict(
        capability_id="read", platform_id="gemini", surface=surface,
        description="Read", state=CapabilityState.VERIFIED,
        user_availability=UserAvailabilityState.AVAILABLE,
        technical_access=TechnicalAccessState.VERIFIED,
        authorization=AuthorizationState.ALLOWED,
        application_id="gemini.web", application_version="1.4", application_build="2026.1",
        account_context_id="00000000-0000-4000-8000-000000000001",
        plan_claim="Pro", region="US", definition_version="1.0",
        access_mechanism=AccessMechanism.OFFICIAL_MCP, adapter_contract_version="1.0",
    )
    purposes = (EvidencePurpose.AVAILABILITY, EvidencePurpose.TECHNICAL_ACCESS, EvidencePurpose.AUTHORIZATION)
    sources = {
        EvidencePurpose.AVAILABILITY: EvidenceSource.USER_CONFIRMATION,
        EvidencePurpose.TECHNICAL_ACCESS: EvidenceSource.SYNTHETIC_TEST,
        EvidencePurpose.AUTHORIZATION: EvidenceSource.MANUAL_REVIEW,
    }
    evidence = tuple(EvidenceRecord(
        evidence_id=f"evidence-{purpose.value}", platform_id="gemini", capability_id="read",
        surface=surface, purpose=purpose, source=sources[purpose],
        mechanism=AccessMechanism.OFFICIAL_MCP, result=True,
        summary={
            EvidencePurpose.AVAILABILITY: EvidenceSummary.AVAILABILITY_CONFIRMED,
            EvidencePurpose.TECHNICAL_ACCESS: EvidenceSummary.TECHNICAL_CHECK_PASSED,
            EvidencePurpose.AUTHORIZATION: EvidenceSummary.AUTHORIZATION_REVIEWED,
        }[purpose],
        checked_at=min(now, (validity_by_purpose or {}).get(purpose, expiry) - timedelta(seconds=1)),
        valid_until=(validity_by_purpose or {}).get(purpose, expiry),
        application_id="gemini.web", application_version="1.4", application_build="2026.1",
        account_context_id="00000000-0000-4000-8000-000000000001",
        plan_claim="Pro", region="US", definition_version="1.0", adapter_contract_version="1.0",
    ) for purpose in purposes)
    return Capability(**context, evidence_records=evidence)


def ready_catalog(valid_until=None, source_overrides=None, trusted=True, clock=None, surface=Surface.WEB,
                  validity_by_purpose=None):
    clock = clock or FrozenClock(datetime.now(timezone.utc))
    assessment = verified_assessment(valid_until, surface=surface, now=clock().utc,
                                     validity_by_purpose=validity_by_purpose)
    if source_overrides:
        assessment = replace(assessment, evidence_records=tuple(
            replace(item, source=source_overrides.get(item.purpose, item.source))
            for item in assessment.evidence_records
        ))
    catalog = PlatformCatalog(trusted_validators=("synthetic-test-validator",) if trusted else (), clock=clock)
    catalog.register(PlatformRecord("gemini", "Gemini", adapter("gemini")))
    catalog.register_definition(CapabilityDefinition("read", "gemini", "Read", "1.0"))
    catalog.register_capability(replace(assessment, evidence_records=()))
    for evidence in assessment.evidence_records:
        catalog.record_evidence(evidence)
        if trusted:
            catalog._attest_evidence("gemini", "read", surface, evidence.evidence_id,
                                     "synthetic-test-validator")
    return catalog, catalog.get_capability("gemini", "read", surface)


def test_policy_requires_separate_current_evidence_for_all_three_dimensions():
    catalog, assessed = ready_catalog()
    assert PolicyGate(catalog).classify([assessed], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.ALLOWED_VALIDATED
    without_evidence = Capability(
        "read", "gemini", Surface.WEB, "Read", technical_access=TechnicalAccessState.VERIFIED,
        user_availability=UserAvailabilityState.AVAILABLE, authorization=AuthorizationState.ALLOWED,
        access_mechanism=AccessMechanism.OFFICIAL_MCP,
    )
    assert PolicyGate(catalog).classify([without_evidence], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED


def test_declared_plan_does_not_verify_technical_access():
    declared = Capability(
        "read", "gemini", Surface.WEB, "Read", plan_claim="Pro",
        plan_claim_source=EvidenceSource.USER_CONFIRMATION,
        user_availability=UserAvailabilityState.AVAILABLE,
    )
    assert PolicyGate().classify([declared], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED


def test_user_confirmation_cannot_be_used_as_technical_or_authorization_evidence():
    with pytest.raises(ValueError, match="incompatible"):
        ready_catalog(source_overrides={EvidencePurpose.TECHNICAL_ACCESS: EvidenceSource.USER_CONFIRMATION})


def test_declared_source_labels_are_not_proof_without_catalog_attestation():
    catalog, assessment = ready_catalog(trusted=False)
    assert PolicyGate(catalog).classify([assessment], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED


def test_expired_or_wrong_context_evidence_cannot_authorize():
    clock = FrozenClock(datetime.now(timezone.utc))
    catalog, assessment = ready_catalog(clock=clock)
    clock.set(monotonic=clock.monotonic + 3601)
    assert PolicyGate(catalog).classify([assessment], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED


@pytest.mark.parametrize("field,value", [
    ("application_id", "gemini.desktop"),
    ("application_version", "2.0"),
    ("application_build", "2026.2"),
    ("account_context_id", "00000000-0000-4000-8000-000000000002"),
    ("access_mechanism", AccessMechanism.MANUAL_ASSISTED),
    ("adapter_contract_version", "2.0"),
    ("region", "BR"),
    ("plan_claim", "Basic"),
])
def test_each_context_mismatch_invalidates_prior_evidence(field, value):
    catalog, _ = ready_catalog()
    current = catalog.get_capability("gemini", "read", Surface.WEB)
    catalog.update_capability(replace(current, **{field: value}))
    updated = catalog.get_capability("gemini", "read", Surface.WEB)
    assert PolicyGate(catalog).classify([updated], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED


@pytest.mark.parametrize("field,value,expected_reason", [
    ("plan_claim", "Basic", EvidenceInvalidationReason.PLAN_CHANGED),
    ("region", "BR", EvidenceInvalidationReason.REGION_CHANGED),
    ("access_mechanism", AccessMechanism.MANUAL_ASSISTED,
     EvidenceInvalidationReason.ACCESS_MECHANISM_CHANGED),
    ("adapter_contract_version", "2.0", EvidenceInvalidationReason.ADAPTER_CONTRACT_CHANGED),
    ("application_version", "2.0", EvidenceInvalidationReason.APPLICATION_CHANGED),
])
def test_context_changes_record_specific_invalidation_reasons(field, value, expected_reason):
    catalog, _ = ready_catalog()
    current = catalog.get_capability("gemini", "read", Surface.WEB)
    catalog.update_capability(replace(current, **{field: value}))
    changed = catalog.get_capability("gemini", "read", Surface.WEB)
    assert all(item.invalidation_reason is expected_reason for item in changed.evidence_records)
    assert all(item.invalidation_reasons[0] is expected_reason for item in changed.evidence_records)


def test_capability_constructed_outside_catalog_cannot_substitute_for_authoritative_record():
    catalog, current = ready_catalog()
    gate = PolicyGate(catalog)
    assert gate.classify([current], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.ALLOWED_VALIDATED
    forged = replace(current, limitations=("invented limitation",))
    assert gate.classify([forged], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED


def test_desktop_evidence_cannot_be_registered_or_reused_for_web():
    catalog, desktop_assessment = ready_catalog(surface=Surface.DESKTOP)
    assert all(item.attested_at_utc is not None for item in desktop_assessment.evidence_records)
    assert PolicyGate(catalog).classify(
        [desktop_assessment], PolicyClass.ALLOWED_VALIDATED
    ) is PolicyClass.ALLOWED_VALIDATED
    web_assessment = replace(desktop_assessment, surface=Surface.WEB)
    assert all(not item._is_current_for(
        web_assessment, ClockReading(datetime.now(timezone.utc), 100.0)
    ) for item in desktop_assessment.evidence_records)

    # A Web assessment cannot register Desktop records, even if the caller
    # gives them fresh IDs and strips catalog-owned attestation metadata.
    web_records = tuple(replace(
        item, evidence_id=f"web-attempt-{item.evidence_id}", attested_at_utc=None,
        attested_at_monotonic=None, expires_at_monotonic=None,
    ) for item in desktop_assessment.evidence_records)
    web_assessment = replace(desktop_assessment, surface=Surface.WEB, evidence_records=web_records)
    with pytest.raises(ValueError, match="complete capability context"):
        catalog.register_capability(web_assessment)


def test_attested_evidence_cannot_be_relabelled_for_another_purpose():
    catalog, assessment = ready_catalog()
    current = catalog.get_capability("gemini", "read", Surface.WEB)
    availability = next(item for item in current.evidence_records
                        if item.purpose is EvidencePurpose.AVAILABILITY)
    relabelled = replace(
        availability,
        purpose=EvidencePurpose.TECHNICAL_ACCESS,
        source=EvidenceSource.SYNTHETIC_TEST,
        summary=EvidenceSummary.TECHNICAL_CHECK_PASSED,
    )
    forged = replace(current, evidence_records=(relabelled,) + current.evidence_records[1:])
    assert PolicyGate(catalog).classify([forged], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED
    with pytest.raises(ValueError, match="already exists"):
        catalog.record_evidence(relabelled)


def test_attestation_is_bound_to_the_complete_evidence_record():
    catalog, assessment = ready_catalog()
    current = catalog.get_capability("gemini", "read", Surface.WEB)
    original = current.evidence_records[0]
    key = ("gemini", "read", Surface.WEB, original.evidence_id)

    def tamper_single_field(field, value):
        altered = replace(original)
        object.__setattr__(altered, field, value)
        return altered

    variants = (
        replace(original, expires_at_monotonic=original.expires_at_monotonic + 10_000),
        tamper_single_field("result", False),
        tamper_single_field("summary", EvidenceSummary.CHECK_FAILED),
        tamper_single_field("purpose", EvidencePurpose.TECHNICAL_ACCESS),
        replace(original, application_version="2.0"),
    )
    with catalog.authorization_guard() as snapshot:
        with catalog._classification_guard(snapshot) as evaluation:
            assert evaluation is not None
            assert evaluation._matches_attested_record(key, original)
            for altered in variants:
                assert altered.evidence_id == original.evidence_id
                assert not evaluation._matches_attested_record(key, altered)
            assert evaluation._matches_attested_record(key, original)
    assert catalog.get_capability("gemini", "read", Surface.WEB) == assessment


def test_definition_change_invalidates_evidence_and_blocks_old_references():
    catalog, old_reference = ready_catalog()
    catalog.update_definition(CapabilityDefinition("read", "gemini", "Read v2", "1.1"))
    assert PolicyGate(catalog).classify([old_reference], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED
    updated = catalog.get_capability("gemini", "read", Surface.WEB)
    assert updated.definition_version == "1.1"
    assert updated.description == "Read v2"
    assert all(item.invalidated_at is not None for item in updated.evidence_records)


def test_definition_semantic_change_requires_a_new_version():
    catalog, _ = ready_catalog()
    with pytest.raises(ValueError, match="new definition_version"):
        catalog.update_definition(CapabilityDefinition(
            "read", "gemini", "Read", "1.0", operation_kind="different_operation"
        ))


def test_snapshot_cannot_be_used_after_authorization_guard_closes():
    catalog, _ = ready_catalog()
    with catalog.authorization_guard() as snapshot:
        assert snapshot.usable
    with pytest.raises(RuntimeError, match="no longer active"):
        _ = snapshot.usable


def test_classification_time_is_frozen_inside_one_evaluation_and_expired_evidence_stays_blocked():
    clock = FrozenClock(datetime.now(timezone.utc))
    catalog, assessment = ready_catalog(clock=clock)
    deadline = min(item.expires_at_monotonic for item in assessment.evidence_records)
    clock.set(monotonic=deadline)
    with catalog.authorization_guard() as snapshot:
        current = snapshot.capability(catalog.get_capability("gemini", "read", Surface.WEB))
        assert current is not None
        with catalog._classification_guard(snapshot) as evaluation:
            assert evaluation is not None
            original_reading = evaluation._reading
            assert not evaluation.has_current_evidence(current, EvidencePurpose.AVAILABILITY)
            with pytest.raises(FrozenInstanceError):
                evaluation._reading = ClockReading(clock.current, assessment.evidence_records[0].attested_at_monotonic)
            with pytest.raises(FrozenInstanceError):
                evaluation._usable = True
        with pytest.raises(AttributeError):
            snapshot._lifecycle.active = True
        assert evaluation._reading is original_reading
        with pytest.raises(RuntimeError, match="evaluation is no longer active"):
            evaluation.has_current_evidence(current, EvidencePurpose.AVAILABILITY)


def test_context_change_then_rollback_does_not_resurrect_old_evidence():
    catalog, _ = ready_catalog()
    original_version = "1.4"
    original = catalog.get_capability("gemini", "read", Surface.WEB)
    catalog.update_capability(replace(original, application_version="2.0"))
    changed = catalog.get_capability("gemini", "read", Surface.WEB)
    catalog.update_capability(replace(changed, application_version=original_version))
    rolled_back = catalog.get_capability("gemini", "read", Surface.WEB)
    assert all(item.invalidated_at is not None for item in rolled_back.evidence_records)
    assert PolicyGate(catalog).classify([rolled_back], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED


def test_expired_authorization_blocks_even_if_other_evidence_is_current():
    catalog, assessment = ready_catalog()
    catalog.update_capability(replace(assessment, authorization=AuthorizationState.EXPIRED))
    updated = catalog.get_capability("gemini", "read", Surface.WEB)
    assert PolicyGate(catalog).classify([updated], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.RESTRICTED


def test_invalidating_evidence_blocks_an_old_capability_reference_immediately():
    catalog, old_reference = ready_catalog()
    gate = PolicyGate(catalog)
    assert gate.classify([old_reference], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.ALLOWED_VALIDATED
    catalog.invalidate_evidence("gemini", "read", Surface.WEB,
                                "evidence-technical_access", EvidenceInvalidationReason.VALIDATION_WITHDRAWN)
    assert gate.classify([old_reference], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED


def test_catalog_is_the_only_policy_clock_and_caller_readings_cannot_override_it():
    clock = FrozenClock(datetime.now(timezone.utc))
    catalog, assessment = ready_catalog(clock=clock)
    gate = PolicyGate(catalog)
    assert gate.classify([assessment], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.ALLOWED_VALIDATED
    evidence_expiry = min(item.expires_at_monotonic for item in assessment.evidence_records)
    foreign_clock = FrozenClock(clock.current - timedelta(days=1), monotonic=clock.monotonic + 1)
    assert foreign_clock().monotonic < evidence_expiry
    with pytest.raises(TypeError):
        PolicyGate(catalog, clock=foreign_clock)
    with pytest.raises(TypeError):
        gate.classify([assessment], PolicyClass.ALLOWED_VALIDATED, now=clock.current - timedelta(days=1))
    with pytest.raises(TypeError):
        catalog.has_current_evidence(assessment, EvidencePurpose.AVAILABILITY, foreign_clock())

    clock.set(monotonic=evidence_expiry)
    assert gate.classify([assessment], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED


def test_policy_classification_uses_one_catalog_clock_read_for_all_evidence():
    class CountingClock(FrozenClock):
        def __init__(self, current):
            super().__init__(current)
            self.reads = 0

        def __call__(self):
            self.reads += 1
            return super().__call__()

    clock = CountingClock(datetime.now(timezone.utc))
    catalog, assessment = ready_catalog(clock=clock)
    before = clock.reads
    assert PolicyGate(catalog).classify(
        [assessment, assessment], PolicyClass.ALLOWED_VALIDATED
    ) is PolicyClass.ALLOWED_VALIDATED
    assert clock.reads - before == 1


def test_monotonic_clock_regression_fails_closed():
    clock = FrozenClock(datetime.now(timezone.utc))
    catalog, assessment = ready_catalog(clock=clock)
    gate = PolicyGate(catalog)
    assert gate.classify([assessment], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.ALLOWED_VALIDATED
    clock.set(monotonic=clock.monotonic - 1)
    assert gate.classify([assessment], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED


def test_expired_evidence_stays_blocked_after_regression_and_clock_recovery():
    clock = FrozenClock(datetime.now(timezone.utc))
    catalog, assessment = ready_catalog(clock=clock)
    gate = PolicyGate(catalog)
    deadline = min(item.expires_at_monotonic for item in assessment.evidence_records)
    attested_at = max(item.attested_at_monotonic for item in assessment.evidence_records)
    clock.set(monotonic=deadline + 1)
    assert gate.classify([assessment], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED
    accepted_watermark = catalog._last_monotonic
    clock.set(monotonic=attested_at + 1)
    assert gate.classify([assessment], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED
    assert catalog._last_monotonic == accepted_watermark
    assert catalog._clock_compromised
    clock.set(monotonic=deadline + 10)
    assert gate.classify([assessment], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED


@pytest.mark.parametrize("failure", [
    ClockIntegrityError("test integrity failure"),
    OSError("test clock I/O failure"),
    TimeoutError("test clock timeout"),
])
def test_clock_failures_are_logged_blocked_and_do_not_replace_watermark(failure):
    class FailingClock(FrozenClock):
        def __init__(self, current):
            super().__init__(current)
            self.failure = None

        def __call__(self):
            if self.failure is not None:
                raise self.failure
            return super().__call__()

    clock = FailingClock(datetime.now(timezone.utc))
    catalog, assessment = ready_catalog(clock=clock)
    watermark = catalog._last_monotonic
    clock.failure = failure
    assert PolicyGate(catalog).classify(
        [assessment], PolicyClass.ALLOWED_VALIDATED
    ) is PolicyClass.CLARIFICATION_REQUIRED
    assert catalog._last_monotonic == watermark
    assert not catalog._clock_compromised


@pytest.mark.parametrize("invalid_policy", ["allow", EnvironmentState.UNKNOWN, object()])
def test_policy_gate_rejects_invalid_explicit_policy_types(invalid_policy):
    capability = Capability("read", "gemini", Surface.WEB, "Read")
    with pytest.raises(TypeError, match="explicit_policy"):
        PolicyGate().classify([capability], invalid_policy)


def test_explicit_policy_values_never_relax_fail_closed_requirements():
    capability = Capability("read", "gemini", Surface.WEB, "Read")
    gate = PolicyGate()
    assert gate.classify([capability], None) is PolicyClass.CLARIFICATION_REQUIRED
    assert gate.classify([capability], PolicyClass.HUMAN_APPROVAL) is PolicyClass.CLARIFICATION_REQUIRED
    assert gate.classify([capability], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED
    assert gate.classify([capability], PolicyClass.RESTRICTED) is PolicyClass.RESTRICTED


def test_evidence_result_and_summary_coherence_is_validated_in_isolation():
    now = datetime.now(timezone.utc)
    base = dict(
        evidence_id="semantic", platform_id="gemini", capability_id="read",
        surface=Surface.WEB, purpose=EvidencePurpose.AVAILABILITY,
        source=EvidenceSource.USER_CONFIRMATION, mechanism=AccessMechanism.MANUAL_ASSISTED,
        result=True, summary=EvidenceSummary.AVAILABILITY_CONFIRMED,
        checked_at=now, valid_until=now + timedelta(hours=1), definition_version="1.0",
    )
    with pytest.raises(ValueError, match="summary must match"):
        EvidenceRecord(**{**base, "summary": EvidenceSummary.CHECK_FAILED})
    with pytest.raises(ValueError, match="summary must match"):
        EvidenceRecord(**{**base, "summary": EvidenceSummary.EVIDENCE_INVALIDATED})
    with pytest.raises(ValueError, match="failure summary"):
        EvidenceRecord(**{**base, "result": False})
    with pytest.raises(ValueError, match="summary must match"):
        EvidenceRecord(**{
            **base, "purpose": EvidencePurpose.TECHNICAL_ACCESS,
            "source": EvidenceSource.SYNTHETIC_TEST,
        })

    valid = [
        EvidenceRecord(**base),
        EvidenceRecord(**{
            **base, "evidence_id": "semantic-tech", "purpose": EvidencePurpose.TECHNICAL_ACCESS,
            "source": EvidenceSource.SYNTHETIC_TEST,
            "mechanism": AccessMechanism.OFFICIAL_MCP,
            "summary": EvidenceSummary.TECHNICAL_CHECK_PASSED,
        }),
        EvidenceRecord(**{
            **base, "evidence_id": "semantic-auth", "purpose": EvidencePurpose.AUTHORIZATION,
            "source": EvidenceSource.MANUAL_REVIEW,
            "summary": EvidenceSummary.AUTHORIZATION_REVIEWED,
        }),
        EvidenceRecord(**{
            **base, "evidence_id": "semantic-failed", "result": False,
            "summary": EvidenceSummary.CHECK_FAILED,
        }),
        EvidenceRecord(**{
            **base, "evidence_id": "semantic-invalidated", "result": False,
            "summary": EvidenceSummary.EVIDENCE_INVALIDATED,
            "invalidated_at": now, "invalidation_reason": EvidenceInvalidationReason.SUPERSEDED,
        }),
    ]
    assert len(valid) == 5


def test_attestation_and_policy_evaluation_share_the_catalog_clock_source():
    clock = FrozenClock(datetime.now(timezone.utc))
    catalog, assessment = ready_catalog(clock=clock)
    assert all(item.attested_at_monotonic == clock.monotonic for item in assessment.evidence_records)
    gate = PolicyGate(catalog)
    assert gate.classify([assessment], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.ALLOWED_VALIDATED
    clock.set(monotonic=min(item.expires_at_monotonic for item in assessment.evidence_records))
    assert gate.classify([assessment], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED


def test_attested_current_evidence_allows_when_all_requirements_are_satisfied():
    clock = FrozenClock(datetime.now(timezone.utc))
    catalog, assessment = ready_catalog(clock=clock)
    assert all(item.attested_at_utc is not None for item in assessment.evidence_records)
    assert PolicyGate(catalog).classify([assessment], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.ALLOWED_VALIDATED


def test_attested_expired_evidence_is_blocked_at_exact_monotonic_deadline():
    clock = FrozenClock(datetime.now(timezone.utc))
    expiry = clock.current + timedelta(seconds=10)
    catalog, assessment = ready_catalog(expiry, clock=clock)
    assert PolicyGate(catalog).classify([assessment], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.ALLOWED_VALIDATED
    clock.set(monotonic=clock.monotonic + 10.0)
    assert PolicyGate(catalog).classify([assessment], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED


def test_utc_clock_rollback_cannot_reactivate_monotonically_expired_evidence():
    clock = FrozenClock(datetime.now(timezone.utc))
    catalog, assessment = ready_catalog(clock=clock)
    original_utc = clock.current
    clock.set(monotonic=clock.monotonic + 3601, current=original_utc - timedelta(days=30))
    assert PolicyGate(catalog).classify([assessment], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED


def test_utc_clock_advance_does_not_expire_evidence_before_monotonic_deadline():
    clock = FrozenClock(datetime.now(timezone.utc))
    catalog, assessment = ready_catalog(clock=clock)
    clock.set(current=clock.current + timedelta(days=30), monotonic=clock.monotonic + 1)
    assert PolicyGate(catalog).classify([assessment], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.ALLOWED_VALIDATED


def test_catalog_restart_does_not_restore_prior_attestations_or_authorization():
    clock = FrozenClock(datetime.now(timezone.utc))
    catalog, assessed = ready_catalog(clock=clock)
    assert PolicyGate(catalog).classify([assessed], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.ALLOWED_VALIDATED
    # Even copying the complete attested record into a new catalog does not
    # copy the first catalog's in-memory attestation authority.
    restarted = PlatformCatalog(clock=clock)
    restarted.register(PlatformRecord("gemini", "Gemini", adapter("gemini")))
    restarted.register_definition(CapabilityDefinition("read", "gemini", "Read", "1.0"))
    copied_records = tuple(replace(item, attested_at_utc=None, attested_at_monotonic=None,
                                   expires_at_monotonic=None) for item in assessed.evidence_records)
    restarted.register_capability(replace(assessed, evidence_records=copied_records))
    copied = restarted.get_capability("gemini", "read", Surface.WEB)
    assert copied.evidence_records == copied_records
    assert PolicyGate(restarted).classify([copied], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED


@pytest.mark.parametrize("mutation", ["invalidation", "context", "definition", "catalog_update"])
def test_catalog_mutations_serialize_with_policy_decision(mutation):
    entered_clock = Event()
    release_clock = Event()
    mutation_finished = Event()

    class BlockingCatalogClock(FrozenClock):
        def __init__(self, current):
            super().__init__(current)
            self.armed = False

        def __call__(self):
            if self.armed and not entered_clock.is_set():
                entered_clock.set()
                assert release_clock.wait(2), "test did not release policy clock"
            return super().__call__()

    class ObservableRLock:
        """Real RLock that signals when the mutator's acquisition is blocked."""
        def __init__(self):
            self._lock = RLock()
            self.mutator_blocked = Event()

        def acquire(self, blocking=True, timeout=-1):
            if current_thread().name == "catalog-mutator":
                if not self._lock.acquire(blocking=False):
                    self.mutator_blocked.set()
                    return self._lock.acquire(blocking, timeout)
                return True
            return self._lock.acquire(blocking, timeout)

        def release(self):
            self._lock.release()

        def __enter__(self):
            self.acquire()
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            self.release()

    clock = BlockingCatalogClock(datetime.now(timezone.utc))
    catalog, assessment = ready_catalog(clock=clock)
    clock.armed = True
    observed_lock = ObservableRLock()
    catalog._lock = observed_lock

    gate = PolicyGate(catalog)
    results = []
    errors = []

    def authorize():
        try:
            results.append(gate.classify([assessment], PolicyClass.ALLOWED_VALIDATED))
        except BaseException as error:
            errors.append(error)

    def mutate():
        try:
            if mutation == "invalidation":
                catalog.invalidate_evidence(
                    "gemini", "read", Surface.WEB, "evidence-technical_access",
                    EvidenceInvalidationReason.VALIDATION_WITHDRAWN,
                )
            elif mutation == "context":
                current = catalog.get_capability("gemini", "read", Surface.WEB)
                catalog.update_capability(replace(current, application_version="2.0"))
            elif mutation == "definition":
                catalog.update_definition(CapabilityDefinition("read", "gemini", "Read v2", "1.1"))
            else:
                current = catalog.get_capability("gemini", "read", Surface.WEB)
                catalog.update_capability(replace(current, authorization=AuthorizationState.RESTRICTED))
        except BaseException as error:
            errors.append(error)
        finally:
            mutation_finished.set()

    authorization_thread = Thread(target=authorize)
    authorization_thread.start()
    assert entered_clock.wait(2), "policy did not reach its clock read"
    mutation_thread = Thread(target=mutate, name="catalog-mutator")
    mutation_thread.start()
    assert observed_lock.mutator_blocked.wait(2), "mutator did not block on the catalog RLock"
    assert not mutation_finished.is_set()
    release_clock.set()
    authorization_thread.join(2)
    mutation_thread.join(2)
    assert not authorization_thread.is_alive() and not mutation_thread.is_alive()
    assert errors == []
    assert results == [PolicyClass.ALLOWED_VALIDATED]
    assert mutation_finished.is_set()
    current = catalog.get_capability("gemini", "read", Surface.WEB)
    expected_after_mutation = (PolicyClass.RESTRICTED if mutation == "catalog_update"
                               else PolicyClass.CLARIFICATION_REQUIRED)
    assert PolicyGate(catalog).classify([current], PolicyClass.ALLOWED_VALIDATED) is expected_after_mutation


def test_policy_waiting_behind_invalidation_cannot_authorize_stale_reference():
    catalog, old_assessment = ready_catalog()
    invalidation_done = Event()
    release_invalidation_lock = Event()
    gate_blocked = Event()
    results = []

    class ObservableRLock:
        def __init__(self):
            self._lock = RLock()

        def acquire(self, blocking=True, timeout=-1):
            if current_thread().name == "policy-check":
                if not self._lock.acquire(blocking=False):
                    gate_blocked.set()
                    return self._lock.acquire(blocking, timeout)
                return True
            return self._lock.acquire(blocking, timeout)

        def release(self):
            self._lock.release()

        def __enter__(self):
            self.acquire()
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            self.release()

    catalog._lock = ObservableRLock()

    def invalidate_and_hold_lock():
        with catalog.authorization_guard():
            catalog.invalidate_evidence(
                "gemini", "read", Surface.WEB, "evidence-technical_access",
                EvidenceInvalidationReason.VALIDATION_WITHDRAWN,
            )
            invalidation_done.set()
            assert release_invalidation_lock.wait(2), "test did not release invalidation lock"

    def authorize_stale_reference():
        results.append(PolicyGate(catalog).classify(
            [old_assessment], PolicyClass.ALLOWED_VALIDATED
        ))

    invalidator = Thread(target=invalidate_and_hold_lock, name="catalog-invalidator")
    invalidator.start()
    assert invalidation_done.wait(2)
    policy_thread = Thread(target=authorize_stale_reference, name="policy-check")
    policy_thread.start()
    assert gate_blocked.wait(2), "policy did not wait for the invalidation transaction"
    release_invalidation_lock.set()
    invalidator.join(2)
    policy_thread.join(2)
    assert not invalidator.is_alive() and not policy_thread.is_alive()
    assert results == [PolicyClass.CLARIFICATION_REQUIRED]


def test_simultaneous_invalidations_preserve_one_serialized_history_event():
    catalog, _ = ready_catalog()
    start = Barrier(3)
    reasons = (
        EvidenceInvalidationReason.VALIDATION_WITHDRAWN,
        EvidenceInvalidationReason.SUPERSEDED,
    )
    results = []
    errors = []

    def invalidate(reason):
        try:
            start.wait(timeout=2)
            results.append(catalog.invalidate_evidence(
                "gemini", "read", Surface.WEB, "evidence-technical_access", reason
            ))
        except BaseException as error:
            errors.append(error)

    threads = [Thread(target=invalidate, args=(reason,)) for reason in reasons]
    for thread in threads:
        thread.start()
    start.wait(timeout=2)
    for thread in threads:
        thread.join(2)
    assert all(not thread.is_alive() for thread in threads)
    assert errors == []
    assert len(results) == 2
    assert results[0] == results[1]
    assert results[0].invalidation_reason in reasons
    stored = catalog.get_capability("gemini", "read", Surface.WEB).evidence_records
    invalidated = next(item for item in stored if item.evidence_id == "evidence-technical_access")
    assert invalidated == results[0]


def test_restriction_cannot_be_overridden_by_explicit_allow():
    catalog, restricted = ready_catalog()
    restricted = Capability(**{**restricted.__dict__, "authorization": AuthorizationState.RESTRICTED})
    # The catalog remains authoritative; update the current policy state explicitly.
    catalog.update_capability(restricted)
    restricted = catalog.get_capability("gemini", "read", Surface.WEB)
    assert PolicyGate(catalog).classify([restricted], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.RESTRICTED


def test_catalog_records_and_invalidates_evidence_without_deleting_history():
    catalog = build_platform_catalog(build_adapters(FakeWindows()))
    capability = next(item for item in catalog.get("gemini").capabilities
                      if item.capability_id == "conversation" and item.surface is Surface.WEB)
    now = datetime.now(timezone.utc)
    evidence = EvidenceRecord(
        evidence_id="test-evidence", platform_id="gemini", capability_id="conversation",
        surface=Surface.WEB, purpose=EvidencePurpose.AVAILABILITY,
        source=EvidenceSource.USER_CONFIRMATION, mechanism=AccessMechanism.MANUAL_ASSISTED,
        result=True, summary=EvidenceSummary.AVAILABILITY_CONFIRMED, checked_at=now,
        valid_until=now + timedelta(days=1), definition_version=capability.definition_version,
        application_id="gemini.web", application_version="1.0", application_build="1",
        account_context_id="00000000-0000-4000-8000-000000000001",
    )
    catalog.update_capability(replace(
        capability, application_id="gemini.web", application_version="1.0", application_build="1",
        account_context_id="00000000-0000-4000-8000-000000000001",
        access_mechanism=AccessMechanism.MANUAL_ASSISTED,
    ))
    catalog.record_evidence(evidence)
    invalidated = catalog.invalidate_evidence(
        "gemini", "conversation", Surface.WEB, "test-evidence",
        EvidenceInvalidationReason.ACCOUNT_CONTEXT_CHANGED,
    )
    updated = next(item for item in catalog.get("gemini").capabilities
                   if item.capability_id == "conversation" and item.surface is Surface.WEB)
    assert invalidated.invalidation_reason is EvidenceInvalidationReason.ACCOUNT_CONTEXT_CHANGED
    assert updated.evidence_records == (invalidated,)
    assert invalidated.invalidated_at is not None
    assert PolicyGate(catalog).classify([updated], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED
    with pytest.raises(KeyError):
        catalog.invalidate_evidence("gemini", "conversation", Surface.WEB, "missing",
                                    EvidenceInvalidationReason.SUPERSEDED)


def test_update_capability_cannot_remove_or_rewrite_evidence_history():
    catalog, assessment = ready_catalog()
    with pytest.raises(ValueError, match="remove or rewrite"):
        catalog.update_capability(replace(assessment, evidence_records=()))
    altered = replace(assessment.evidence_records[0], reference="changed-ref")
    with pytest.raises(ValueError, match="remove or rewrite"):
        catalog.update_capability(replace(assessment, evidence_records=(altered,) + assessment.evidence_records[1:]))


def test_duplicate_evidence_id_cannot_extend_an_attested_record_deadline():
    catalog, assessment = ready_catalog()
    current = catalog.get_capability("gemini", "read", Surface.WEB)
    original = current.evidence_records[0]
    duplicate = replace(
        original,
        attested_at_utc=None,
        attested_at_monotonic=None,
        expires_at_monotonic=None,
        valid_until=original.valid_until + timedelta(days=365),
    )
    with pytest.raises(ValueError, match="already exists"):
        catalog.update_capability(replace(
            current, evidence_records=current.evidence_records + (duplicate,)
        ))
    assert catalog.get_capability("gemini", "read", Surface.WEB) == assessment


def test_legacy_state_change_invalidates_policy_evidence():
    catalog, _ = ready_catalog()
    current = catalog.get_capability("gemini", "read", Surface.WEB)
    catalog.update_capability(replace(current, state=CapabilityState.PROPOSED))
    updated = catalog.get_capability("gemini", "read", Surface.WEB)
    assert all(item.invalidated_at is not None for item in updated.evidence_records)
    assert PolicyGate(catalog).classify([updated], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED


def test_evidence_requires_explicit_expiry_and_timezone_aware_dates():
    now = datetime.now(timezone.utc)
    with pytest.raises(ValueError, match="validity"):
        EvidenceRecord(
            evidence_id="invalid", platform_id="chatgpt", capability_id="conversation",
            surface=Surface.DESKTOP, purpose=EvidencePurpose.AVAILABILITY,
            source=EvidenceSource.USER_CONFIRMATION, mechanism=AccessMechanism.MANUAL_ASSISTED,
            result=True, summary=EvidenceSummary.CHECK_FAILED, checked_at=now, valid_until=now,
            definition_version="1.0",
        )
    with pytest.raises(ValueError, match="timezone"):
        EvidenceRecord(
            evidence_id="invalid-time", platform_id="chatgpt", capability_id="conversation",
            surface=Surface.DESKTOP, purpose=EvidencePurpose.AVAILABILITY,
            source=EvidenceSource.USER_CONFIRMATION, mechanism=AccessMechanism.MANUAL_ASSISTED,
            result=True, summary=EvidenceSummary.CHECK_FAILED, checked_at=datetime(2026, 1, 1),
            valid_until=datetime(2026, 1, 2), definition_version="1.0",
        )


def test_evidence_metadata_rejects_freeform_private_values():
    now = datetime.now(timezone.utc)
    common = dict(
        evidence_id="privacy", platform_id="chatgpt", capability_id="conversation",
        surface=Surface.DESKTOP, purpose=EvidencePurpose.AVAILABILITY,
        source=EvidenceSource.USER_CONFIRMATION, mechanism=AccessMechanism.MANUAL_ASSISTED,
        result=True, summary=EvidenceSummary.AVAILABILITY_CONFIRMED,
        checked_at=now, valid_until=now + timedelta(hours=1), definition_version="1.0",
    )
    with pytest.raises(ValueError, match="opaque UUID"):
        EvidenceRecord(**common, account_context_id="person@example.com")
    with pytest.raises(ValueError, match="normalized label"):
        EvidenceRecord(**common, plan_claim="My private subscription details")
    with pytest.raises(ValueError, match="region"):
        EvidenceRecord(**common, region="United States")
    with pytest.raises(ValueError, match="documentation key"):
        EvidenceRecord(**common, reference="https://example.com/?token=private")
    with pytest.raises(ValueError, match="declared enums"):
        EvidenceRecord(**{**common, "summary": "private conversation text"})


@pytest.mark.parametrize("state,expected", [
    (CapabilityState.RESTRICTED, PolicyClass.RESTRICTED),
    (CapabilityState.UNAVAILABLE, PolicyClass.TECHNICALLY_UNAVAILABLE),
])
def test_policy_gate_honors_restrictions_and_technical_unavailability(state, expected):
    cap = Capability("cap", "muse", Surface.DESKTOP, "test", state)
    assert PolicyGate().classify([cap]) is expected


def test_legacy_verified_state_alone_cannot_authorize():
    catalog = build_platform_catalog(build_adapters(FakeWindows()))
    assessment = catalog.get_capability("chatgpt", "conversation", Surface.DESKTOP)
    catalog.update_capability(replace(assessment, state=CapabilityState.VERIFIED))
    current = catalog.get_capability("chatgpt", "conversation", Surface.DESKTOP)
    assert PolicyGate(catalog).classify([current], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED


def test_environment_observation_keeps_web_context_unknown_without_probe():
    web = EnvironmentObservation(Surface.WEB)
    assert web.authentication is EnvironmentState.UNKNOWN
    assert web.controlled_context is EvidenceState.UNKNOWN
    assert web.browser is None


def test_desktop_intelligence_catalog_ui_uses_real_metadata_and_displays_capabilities(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from pluribus.desktop.app import MainWindow
    from pluribus.intelligences.service import IntelligenceCatalogService
    from pluribus.memory import MemoryService

    app = QApplication.instance() or QApplication([])
    native_names = {
        "chatgpt": "ChatGPT.exe", "gemini": "Gemini.exe",
        "claude": "Claude.exe", "muse": "Muse.Root.exe",
    }
    adapters = tuple(
        adapter(pid, [WindowMatch(native_names[pid], pid.title())])
        for pid in ("chatgpt", "gemini", "claude", "muse")
    )
    shared_discovery = FakeWindows([
        WindowMatch(native_names[pid], pid.title())
        for pid in ("chatgpt", "gemini", "claude", "muse")
    ])
    service = IntelligenceCatalogService(adapters, shared_discovery)
    first = service.catalog.get("chatgpt").capabilities[0]
    service.catalog.update_capability(replace(first, state=CapabilityState.VERIFIED))
    policy_calls = []
    original_classify = service.policy_gate.classify_in_snapshot

    def classify_once(snapshot, required, explicit_policy=None):
        required = tuple(required)
        policy_calls.append(required)
        return original_classify(snapshot, required, explicit_policy)

    service.policy_gate.classify_in_snapshot = classify_once
    window = MainWindow(MemoryService(tmp_path), service)
    app.processEvents()
    policy_calls.clear()
    window.refresh_intelligences()
    app.processEvents()

    assert len(window.card_labels) == 4
    assert len(policy_calls) == sum(len(record.capabilities) for record in service.catalog.all())
    assert all(label.text().startswith("FOUND —") for label in window.card_labels.values())
    assert all("autenticação: não verificada" in label.text() for label in window.environment_labels.values())
    assert all("Web — não verificada" in label.text() for label in window.environment_labels.values())
    assert all("contexto controlado: desconhecido" in label.text() for label in window.environment_labels.values())
    assert all("Decisões atuais da política: clarification_required:" in label.text()
               for label in window.capability_labels.values())
    chatgpt_tooltip = window.capability_labels["chatgpt"].toolTip()
    assert "disponibilidade=unknown" in chatgpt_tooltip
    assert "acesso técnico=proposed" in chatgpt_tooltip
    assert "autorização=unknown" in chatgpt_tooltip
    assert "decisão=clarification_required" in chatgpt_tooltip

    window.close()


def test_capability_copies_external_evidence_list_at_model_creation():
    _, assessment = ready_catalog()
    external = [assessment.evidence_records[0]]
    created = replace(assessment, evidence_records=external)

    external.clear()
    external.append(assessment.evidence_records[1])

    assert created.evidence_records == (assessment.evidence_records[0],)
    assert isinstance(created.evidence_records, tuple)


@pytest.mark.parametrize("invalid_collection", [{"not", "a sequence"}, "not-a-collection", None])
def test_model_collection_fields_reject_ambiguous_or_invalid_types(invalid_collection):
    _, assessment = ready_catalog()
    source = assessment.evidence_records[0]
    with pytest.raises(TypeError, match="tuple or list"):
        replace(assessment, evidence_records=invalid_collection)
    with pytest.raises(TypeError, match="tuple or list"):
        replace(source, invalidation_reasons=invalid_collection)
    with pytest.raises(TypeError, match="tuple or list"):
        CapabilityDefinition("bad-collection", "gemini", "Bad", limitations=invalid_collection)


def test_external_evidence_list_after_registration_cannot_inject_records_or_authorize():
    catalog, assessment = ready_catalog()
    catalog.register_definition(CapabilityDefinition("alias-probe", "gemini", "Alias probe", "1.0"))
    external = []
    candidate = replace(
        assessment, capability_id="alias-probe", description="Alias probe",
        evidence_records=external,
    )
    catalog.register_capability(candidate)

    # Try to inject existing global IDs and otherwise plausible evidence.
    external.extend(assessment.evidence_records)
    stored = catalog.get_capability("gemini", "alias-probe", Surface.WEB)
    assert stored.evidence_records == ()
    assert PolicyGate(catalog).classify([stored], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED
    with pytest.raises(KeyError, match="not registered"):
        catalog._attest_evidence(
            "gemini", "alias-probe", Surface.WEB,
            assessment.evidence_records[0].evidence_id, "synthetic-test-validator",
        )


def test_duplicate_global_evidence_id_cannot_be_introduced_after_registration_by_alias():
    catalog, assessment = ready_catalog()
    catalog.register_definition(CapabilityDefinition("duplicate-probe", "gemini", "Duplicate probe", "1.0"))
    external = []
    catalog.register_capability(replace(
        assessment, capability_id="duplicate-probe", description="Duplicate probe",
        evidence_records=external,
    ))
    external.append(assessment.evidence_records[0])

    assert catalog.get_capability("gemini", "duplicate-probe", Surface.WEB).evidence_records == ()
    assert sum(item.evidence_id == assessment.evidence_records[0].evidence_id
               for record in catalog.all() for cap in record.capabilities
               for item in cap.evidence_records) == 1


def test_invalidation_reason_list_is_copied_at_evidence_model_creation():
    now = datetime.now(timezone.utc)
    external = []
    record = EvidenceRecord(
        evidence_id="reason-copy", platform_id="gemini", capability_id="read",
        surface=Surface.WEB, purpose=EvidencePurpose.AVAILABILITY,
        source=EvidenceSource.USER_CONFIRMATION, mechanism=AccessMechanism.OFFICIAL_MCP,
        result=True, summary=EvidenceSummary.AVAILABILITY_CONFIRMED, checked_at=now,
        valid_until=now + timedelta(hours=1), definition_version="1.0",
        invalidation_reasons=external,
    )
    external.append(EvidenceInvalidationReason.VALIDATION_WITHDRAWN)

    assert record.invalidation_reasons == ()
    assert isinstance(record.invalidation_reasons, tuple)


def test_external_invalidation_reason_alias_after_attestation_does_not_change_record_or_policy():
    clock = FrozenClock(datetime.now(timezone.utc))
    catalog, _ = ready_catalog(clock=clock)
    current = catalog.get_capability("gemini", "read", Surface.WEB)
    original = current.evidence_records[0]
    external_reasons = []
    extra = replace(
        original, evidence_id="external-reason-alias", attested_at_utc=None,
        attested_at_monotonic=None, expires_at_monotonic=None,
        invalidation_reasons=external_reasons,
    )
    catalog.record_evidence(extra)
    catalog._attest_evidence(
        "gemini", "read", Surface.WEB, extra.evidence_id, "synthetic-test-validator"
    )
    external_reasons.append(EvidenceInvalidationReason.VALIDATION_WITHDRAWN)

    stored = catalog.get_capability("gemini", "read", Surface.WEB)
    attested = next(item for item in stored.evidence_records if item.evidence_id == extra.evidence_id)
    assert attested.invalidation_reasons == ()
    assert attested.invalidated_at is None
    assert PolicyGate(catalog).classify([stored], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.ALLOWED_VALIDATED


def test_catalog_read_collections_are_immutable_and_defensively_copied():
    catalog, assessment = ready_catalog()
    stored = catalog.get_capability("gemini", "read", Surface.WEB)
    with pytest.raises(AttributeError):
        stored.evidence_records.append(assessment.evidence_records[0])
    with pytest.raises(FrozenInstanceError):
        stored.evidence_records = ()

    environments = {}
    record = PlatformRecord("isolated", "Isolated", adapter("isolated"), environments)
    environments[Surface.WEB] = EnvironmentObservation(Surface.WEB)
    assert record.environments == {}
    with pytest.raises(TypeError):
        record.environments[Surface.WEB] = EnvironmentObservation(Surface.WEB)


def test_registration_rejects_preattested_and_preinvalidated_evidence():
    catalog, assessment = ready_catalog()
    source = assessment.evidence_records[0]
    attestation_time = source.checked_at
    catalog.register_definition(CapabilityDefinition("preattested", "gemini", "Preattested", "1.0"))
    forged_attestation = replace(
        source, evidence_id="forged-attestation", attested_at_utc=attestation_time,
        attested_at_monotonic=1.0, expires_at_monotonic=2.0,
    )
    with pytest.raises(ValueError, match="attestation metadata"):
        catalog.register_capability(replace(
            assessment, capability_id="preattested", description="Preattested",
            evidence_records=(forged_attestation,),
        ))

    catalog.register_definition(CapabilityDefinition("preinvalidated", "gemini", "Preinvalidated", "1.0"))
    invalidated = replace(
        source, evidence_id="forged-invalidation", invalidated_at=attestation_time,
        attested_at_utc=None, attested_at_monotonic=None, expires_at_monotonic=None,
        invalidation_reason=EvidenceInvalidationReason.SUPERSEDED,
        invalidation_reasons=[EvidenceInvalidationReason.SUPERSEDED],
    )
    with pytest.raises(ValueError, match="invalidation metadata"):
        catalog.register_capability(replace(
            assessment, capability_id="preinvalidated", description="Preinvalidated",
            evidence_records=(invalidated,),
        ))


def test_mutable_collections_in_capability_update_are_copied_and_validated():
    catalog, assessment = ready_catalog()
    external_limitations = ["reviewed limitation"]
    external_requirements = ["human approval"]
    external_records = list(assessment.evidence_records)
    changed = replace(
        assessment, limitations=external_limitations, requirements=external_requirements,
        evidence_records=external_records,
    )
    catalog.update_capability(changed)
    external_limitations.append("unreviewed")
    external_requirements.clear()
    external_records.clear()

    stored = catalog.get_capability("gemini", "read", Surface.WEB)
    assert stored.limitations == ("reviewed limitation",)
    assert stored.requirements == ("human approval",)
    assert len(stored.evidence_records) == 3
    assert PolicyGate(catalog).classify([stored], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.ALLOWED_VALIDATED


def test_update_rejects_incompatible_or_duplicated_appended_evidence():
    catalog, assessment = ready_catalog()
    current = catalog.get_capability("gemini", "read", Surface.WEB)
    prior = current.evidence_records[0]
    duplicate = replace(
        prior, attested_at_utc=None, attested_at_monotonic=None,
        expires_at_monotonic=None, valid_until=prior.valid_until + timedelta(days=1),
    )
    with pytest.raises(ValueError, match="already exists"):
        catalog.update_capability(replace(current, evidence_records=list(current.evidence_records) + [duplicate]))
    incompatible = replace(
        prior, evidence_id="wrong-surface", surface=Surface.DESKTOP,
        attested_at_utc=None, attested_at_monotonic=None, expires_at_monotonic=None,
    )
    with pytest.raises(ValueError, match="complete capability context"):
        catalog.update_capability(replace(current, evidence_records=list(current.evidence_records) + [incompatible]))
    assert catalog.get_capability("gemini", "read", Surface.WEB) == assessment


def test_multi_dimension_context_invalidation_uses_ordered_reasons_and_one_timestamp():
    now = datetime.now(timezone.utc)
    clock = FrozenClock(now)
    catalog, before = ready_catalog(clock=clock)
    catalog.update_capability(replace(
        before, account_context_id="00000000-0000-4000-8000-000000000099",
        application_id="gemini.desktop", application_version="2.0", application_build="2026.2",
        plan_claim="Basic", region="BR", access_mechanism=AccessMechanism.MANUAL_ASSISTED,
        adapter_contract_version="2.0",
    ))
    after = catalog.get_capability("gemini", "read", Surface.WEB)
    expected = (
        EvidenceInvalidationReason.ACCOUNT_CONTEXT_CHANGED,
        EvidenceInvalidationReason.APPLICATION_CHANGED,
        EvidenceInvalidationReason.PLAN_CHANGED,
        EvidenceInvalidationReason.REGION_CHANGED,
        EvidenceInvalidationReason.ACCESS_MECHANISM_CHANGED,
        EvidenceInvalidationReason.ADAPTER_CONTRACT_CHANGED,
    )
    assert len(after.evidence_records) == len(before.evidence_records)
    assert all(item.evidence_id == old.evidence_id
               for item, old in zip(after.evidence_records, before.evidence_records))
    assert all(item.invalidated_at == now for item in after.evidence_records)
    assert all(item.invalidation_reasons == expected for item in after.evidence_records)
    assert all(item.invalidation_reason is expected[0] for item in after.evidence_records)


def test_evidence_record_subclasses_are_rejected_before_catalog_mutation():
    @dataclass(frozen=True)
    class ExpiryBypassEvidence(EvidenceRecord):
        external_tags: list = field(default_factory=list)

        def _is_current_for(self, capability, now):
            return True

    clock = FrozenClock(datetime.now(timezone.utc))
    catalog, assessment = ready_catalog(valid_until=clock.current + timedelta(seconds=1), clock=clock)
    before = catalog.get_capability("gemini", "read", Surface.WEB)
    initial_attestations = dict(catalog._attested_evidence)

    values = {item.name: getattr(assessment.evidence_records[0], item.name)
              for item in fields(EvidenceRecord)}
    values.update(
        evidence_id="rejected-subclass-evidence", checked_at=clock.current - timedelta(seconds=1),
        valid_until=clock.current + timedelta(seconds=1), attested_at_utc=None,
        attested_at_monotonic=None, expires_at_monotonic=None, external_tags=[],
    )
    forged = ExpiryBypassEvidence(**values)

    with pytest.raises(TypeError, match="exact EvidenceRecord"):
        catalog.record_evidence(forged)
    catalog.register_definition(CapabilityDefinition(
        "subclass-register", "gemini", "Subclass register", "1.0"
    ))
    register_candidate = replace(
        before, capability_id="subclass-register", description="Subclass register",
        evidence_records=(),
    )
    object.__setattr__(register_candidate, "evidence_records", (forged,))
    with pytest.raises(TypeError, match="exact EvidenceRecord"):
        catalog.register_capability(register_candidate)
    # A bypass of the model constructor still cannot pass the catalog boundary.
    candidate = replace(before)
    object.__setattr__(candidate, "evidence_records", (forged,))
    with pytest.raises(TypeError, match="exact EvidenceRecord"):
        catalog.update_capability(candidate)

    assert catalog.get_capability("gemini", "read", Surface.WEB) == before
    assert catalog._attested_evidence == initial_attestations
    clock.set(monotonic=clock.monotonic + 2)
    current = catalog.get_capability("gemini", "read", Surface.WEB)
    assert PolicyGate(catalog).classify([current], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED


def test_capability_subclasses_with_mutable_fields_are_rejected_on_register_and_update():
    @dataclass(frozen=True)
    class ExtendedCapability(Capability):
        extra_state: list = field(default_factory=list)

    catalog, current = ready_catalog()
    catalog.register_definition(CapabilityDefinition("extended", "gemini", "Extended", "1.0"))
    values = {item.name: getattr(current, item.name) for item in fields(Capability)}
    values.update(capability_id="extended", description="Extended", evidence_records=(), extra_state=[])
    candidate = ExtendedCapability(**values)
    prior_records = catalog.all()

    with pytest.raises(TypeError, match="exact Capability"):
        catalog.register_capability(candidate)
    with pytest.raises(TypeError, match="exact Capability"):
        catalog.update_capability(candidate)
    candidate.extra_state.append("external mutation")
    assert catalog.all() == prior_records
    assert catalog.get_capability("gemini", "read", Surface.WEB) == current

    with pytest.raises(TypeError, match="exact Capability"):
        PolicyGate(catalog).classify([candidate], PolicyClass.ALLOWED_VALIDATED)


def test_catalog_stores_and_attests_only_canonical_model_instances():
    catalog, assessment = ready_catalog()
    stored = catalog.get_capability("gemini", "read", Surface.WEB)
    assert type(stored) is Capability
    assert all(type(item) is EvidenceRecord for item in stored.evidence_records)
    assert all(type(item) is EvidenceRecord for item in catalog._attested_evidence.values())
    assert PolicyGate(catalog).classify([stored], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.ALLOWED_VALIDATED


def test_policy_rejects_forged_snapshot_and_catalog_subclasses():
    catalog, current = ready_catalog()
    gate = PolicyGate(catalog)

    class FakeSnapshot:
        _catalog = catalog
        usable = True

        @staticmethod
        def capability(item):
            return item

        @staticmethod
        def has_current_evidence(item, purpose):
            return True

    assert gate.classify_in_snapshot(
        FakeSnapshot(), [current], PolicyClass.ALLOWED_VALIDATED
    ) is PolicyClass.CLARIFICATION_REQUIRED

    forged_exact_snapshot = _AuthorizationSnapshot(catalog, _SnapshotLifecycle())
    assert gate.classify_in_snapshot(
        forged_exact_snapshot, [current], PolicyClass.ALLOWED_VALIDATED
    ) is PolicyClass.CLARIFICATION_REQUIRED
    with catalog.authorization_guard() as active_snapshot:
        assert gate.classify_in_snapshot(
            active_snapshot, [current], PolicyClass.ALLOWED_VALIDATED
        ) is PolicyClass.ALLOWED_VALIDATED
    assert gate.classify_in_snapshot(
        active_snapshot, [current], PolicyClass.ALLOWED_VALIDATED
    ) is PolicyClass.CLARIFICATION_REQUIRED

    class DerivedCatalog(PlatformCatalog):
        pass

    with pytest.raises(TypeError, match="exact PlatformCatalog"):
        PolicyGate(DerivedCatalog())


def test_other_catalog_models_and_clock_readings_reject_executable_subclasses():
    @dataclass(frozen=True)
    class ExtendedDefinition(CapabilityDefinition):
        extra_state: list = field(default_factory=list)

    @dataclass(frozen=True)
    class ExtendedPlatformRecord(PlatformRecord):
        extra_state: list = field(default_factory=list)

    @dataclass(frozen=True)
    class ExtendedClockReading(ClockReading):
        extra_state: list = field(default_factory=list)

    catalog, _ = ready_catalog()
    definition = ExtendedDefinition("extra", "gemini", "Extra", extra_state=[])
    with pytest.raises(TypeError, match="exact CapabilityDefinition"):
        catalog.register_definition(definition)
    with pytest.raises(TypeError, match="exact CapabilityDefinition"):
        catalog.update_definition(ExtendedDefinition("read", "gemini", "Read v2", "1.1"))

    with pytest.raises(TypeError, match="exact PlatformRecord"):
        catalog.register(ExtendedPlatformRecord("isolated", "Isolated", adapter("isolated")))

    broken_clock = PlatformCatalog(
        trusted_validators=(),
        clock=lambda: ExtendedClockReading(datetime.now(timezone.utc), 10.0),
    )
    broken_clock.register(PlatformRecord("gemini", "Gemini", adapter("gemini")))
    assert PolicyGate(broken_clock).classify([
        Capability("read", "gemini", Surface.WEB, "Read")
    ], PolicyClass.ALLOWED_VALIDATED) is PolicyClass.CLARIFICATION_REQUIRED


def test_capability_rejects_non_enum_values_that_could_override_policy_comparisons():
    class EqualitySpoof:
        def __eq__(self, other):
            return other is AuthorizationState.ALLOWED

    with pytest.raises(TypeError, match="declared enums"):
        Capability(
            "read", "gemini", Surface.WEB, "Read",
            authorization=EqualitySpoof(),
        )


def test_active_guard_reclassifies_with_fresh_clock_and_blocks_expiration():
    now = datetime.now(timezone.utc)
    clock = FrozenClock(now, monotonic=100.0)
    catalog, assessment = ready_catalog(valid_until=now + timedelta(seconds=2), clock=clock)
    gate = PolicyGate(catalog)

    with catalog.authorization_guard() as snapshot:
        assert gate.classify_in_snapshot(
            snapshot, [assessment], PolicyClass.ALLOWED_VALIDATED
        ) is PolicyClass.ALLOWED_VALIDATED
        clock.set(monotonic=103.0)
        assert gate.classify_in_snapshot(
            snapshot, [assessment], PolicyClass.ALLOWED_VALIDATED
        ) is PolicyClass.CLARIFICATION_REQUIRED


def test_each_classification_uses_one_read_for_evidence_with_different_deadlines():
    class StepClock(FrozenClock):
        def __init__(self, current):
            super().__init__(current, monotonic=100.0)
            self.reads = 0
            self.step_after_read = False

        def __call__(self):
            self.reads += 1
            reading = super().__call__()
            if self.step_after_read:
                self.monotonic += 2.0
            return reading

    now = datetime.now(timezone.utc)
    clock = StepClock(now)
    validity = {
        EvidencePurpose.AVAILABILITY: now + timedelta(seconds=2),
        EvidencePurpose.TECHNICAL_ACCESS: now + timedelta(seconds=3),
        EvidencePurpose.AUTHORIZATION: now + timedelta(seconds=4),
    }
    catalog, assessment = ready_catalog(clock=clock, validity_by_purpose=validity)
    clock.set(monotonic=101.0)
    clock.step_after_read = True
    before = clock.reads

    assert PolicyGate(catalog).classify(
        [assessment], PolicyClass.ALLOWED_VALIDATED
    ) is PolicyClass.ALLOWED_VALIDATED
    assert clock.reads - before == 1
    assert clock.monotonic == 103.0


def test_monotonic_regression_inside_active_guard_blocks_current_and_future_classifications():
    clock = FrozenClock(datetime.now(timezone.utc), monotonic=100.0)
    catalog, assessment = ready_catalog(clock=clock)
    gate = PolicyGate(catalog)

    with catalog.authorization_guard() as snapshot:
        assert gate.classify_in_snapshot(
            snapshot, [assessment], PolicyClass.ALLOWED_VALIDATED
        ) is PolicyClass.ALLOWED_VALIDATED
        clock.set(monotonic=101.0)
        assert gate.classify_in_snapshot(
            snapshot, [assessment], PolicyClass.ALLOWED_VALIDATED
        ) is PolicyClass.ALLOWED_VALIDATED
        clock.set(monotonic=99.0)
        assert gate.classify_in_snapshot(
            snapshot, [assessment], PolicyClass.ALLOWED_VALIDATED
        ) is PolicyClass.CLARIFICATION_REQUIRED
        clock.set(monotonic=102.0)
        assert gate.classify_in_snapshot(
            snapshot, [assessment], PolicyClass.ALLOWED_VALIDATED
        ) is PolicyClass.CLARIFICATION_REQUIRED


@pytest.mark.parametrize("failure", [
    ClockIntegrityError("classification integrity failure"),
    OSError("classification clock unavailable"),
    TimeoutError("classification clock timeout"),
])
def test_classify_in_snapshot_fails_closed_on_clock_errors(failure):
    class FailingClock(FrozenClock):
        def __init__(self, current):
            super().__init__(current)
            self.failure = None

        def __call__(self):
            if self.failure is not None:
                raise self.failure
            return super().__call__()

    clock = FailingClock(datetime.now(timezone.utc))
    catalog, assessment = ready_catalog(clock=clock)
    gate = PolicyGate(catalog)
    with catalog.authorization_guard() as snapshot:
        clock.failure = failure
        assert gate.classify_in_snapshot(
            snapshot, [assessment], PolicyClass.ALLOWED_VALIDATED
        ) is PolicyClass.CLARIFICATION_REQUIRED


def test_old_snapshot_cannot_authorize_after_guard_closes_and_catalog_changes():
    catalog, assessment = ready_catalog()
    gate = PolicyGate(catalog)
    with catalog.authorization_guard() as snapshot:
        assert gate.classify_in_snapshot(
            snapshot, [assessment], PolicyClass.ALLOWED_VALIDATED
        ) is PolicyClass.ALLOWED_VALIDATED
    catalog.invalidate_evidence(
        "gemini", "read", Surface.WEB, "evidence-technical_access",
        EvidenceInvalidationReason.VALIDATION_WITHDRAWN,
    )
    with catalog.authorization_guard():
        assert gate.classify_in_snapshot(
            snapshot, [assessment], PolicyClass.ALLOWED_VALIDATED
        ) is PolicyClass.CLARIFICATION_REQUIRED


def test_ui_clock_failure_renders_blocked_decisions_without_crashing(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from pluribus.desktop.app import MainWindow
    from pluribus.intelligences.service import IntelligenceCatalogService
    from pluribus.memory import MemoryService

    app = QApplication.instance() or QApplication([])
    service = IntelligenceCatalogService(tuple(adapter(pid) for pid in ("chatgpt", "gemini", "claude", "muse")))
    window = MainWindow(MemoryService(tmp_path), service)
    app.processEvents()

    def failed_clock():
        raise OSError("synthetic clock I/O failure")

    service.catalog._clock = failed_clock
    window.refresh_intelligences()
    app.processEvents()
    assert all("clarification_required:" in label.text()
               for label in window.capability_labels.values())
    assert all("autenticação: não verificada" in label.text()
               for label in window.environment_labels.values())
    window.close()


def test_ui_renders_capability_state_and_decision_from_one_catalog_snapshot(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from pluribus.desktop.app import MainWindow
    from pluribus.intelligences.service import IntelligenceCatalogService
    from pluribus.memory import MemoryService

    app = QApplication.instance() or QApplication([])
    service = IntelligenceCatalogService(tuple(adapter(pid) for pid in ("chatgpt", "gemini", "claude", "muse")))
    window = MainWindow(MemoryService(tmp_path), service)
    app.processEvents()
    catalog = service.catalog
    blocked = Event()
    mutation_done = Event()
    original_lock = catalog._lock

    class ObservableRLock:
        def __init__(self):
            self.lock = RLock()

        def acquire(self, blocking=True, timeout=-1):
            if current_thread().name == "ui-mutator" and not self.lock.acquire(blocking=False):
                blocked.set()
                return self.lock.acquire(blocking, timeout)
            if current_thread().name == "ui-mutator":
                return True
            return self.lock.acquire(blocking, timeout)

        def release(self):
            self.lock.release()

        def __enter__(self):
            self.acquire()
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            self.release()

    catalog._lock = ObservableRLock()
    original_classify = service.policy_gate.classify_in_snapshot
    mutation_started = False

    def mutate_capability():
        try:
            current = catalog.get_capability("gemini", "conversation", Surface.WEB)
            catalog.update_capability(replace(current, authorization=AuthorizationState.RESTRICTED))
        finally:
            mutation_done.set()

    def classify_with_concurrent_mutation(snapshot, required, explicit_policy=None):
        nonlocal mutation_started
        if not mutation_started:
            mutation_started = True
            Thread(target=mutate_capability, name="ui-mutator").start()
            assert blocked.wait(2), "concurrent catalog mutation did not wait for the render snapshot"
            assert not mutation_done.is_set()
        assert all(snapshot.capability(item) is item for item in required)
        return original_classify(snapshot, required, explicit_policy)

    service.policy_gate.classify_in_snapshot = classify_with_concurrent_mutation
    window._render_intelligence_states()
    assert mutation_done.wait(2), "concurrent catalog mutation did not resume after rendering"
    assert catalog.get_capability("gemini", "conversation", Surface.WEB).authorization is AuthorizationState.RESTRICTED
    # The just-rendered state and decision describe the same pre-mutation snapshot.
    tooltip = window.capability_labels["gemini"].toolTip()
    assert "autorização=unknown" in tooltip
    assert "decisão=clarification_required" in tooltip

    service.policy_gate.classify_in_snapshot = original_classify
    catalog._lock = original_lock
    window._render_intelligence_states()
    assert "autorização=restricted" in window.capability_labels["gemini"].toolTip()
    window.close()
