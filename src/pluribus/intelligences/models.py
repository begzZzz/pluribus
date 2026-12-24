"""Provider-independent states and records for intelligence environments."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import math
import re
import time
from collections.abc import Mapping
from types import MappingProxyType
from uuid import UUID


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class ClockReading:
    """Civil UTC time for records plus process-local monotonic time for expiry."""

    utc: datetime
    monotonic: float

    def __post_init__(self) -> None:
        if type(self.utc) is not datetime or type(self.monotonic) not in (int, float):
            raise TypeError("Clock readings require canonical datetime and numeric values")
        if self.utc.utcoffset() is None or not math.isfinite(self.monotonic):
            raise ValueError("Clock readings require timezone-aware UTC and finite monotonic time")
        object.__setattr__(self, "utc", self.utc.astimezone(timezone.utc))


def system_clock() -> ClockReading:
    monotonic = time.monotonic()
    return ClockReading(datetime.now(timezone.utc), monotonic)


def _immutable_tuple(value: object, field_name: str, item_type: type) -> tuple:
    """Copy a supported collection at the model boundary and reject ambiguous inputs."""
    if not isinstance(value, (tuple, list)):
        raise TypeError(f"{field_name} must be a tuple or list")
    copied = tuple(value)
    if any(type(item) is not item_type for item in copied):
        raise TypeError(f"{field_name} contains an invalid item")
    return copied


class Surface(str, Enum):
    DESKTOP = "desktop"
    WEB = "web"


class EvidenceState(str, Enum):
    UNKNOWN = "unknown"
    YES = "yes"
    NO = "no"


class EnvironmentState(str, Enum):
    UNKNOWN = "unknown"
    NOT_INSTALLED = "not_installed"
    NOT_RUNNING = "not_running"
    RUNNING = "running"
    WINDOW_DETECTED = "window_detected"
    AUTHENTICATED = "authenticated"
    UNAUTHENTICATED = "unauthenticated"
    UNAVAILABLE = "unavailable"
    ERROR = "error"


class DiscoveryState(str, Enum):
    """Result of a read-only environment discovery query."""

    FOUND = "found"
    NOT_FOUND = "not_found"
    INDETERMINATE = "indeterminate"
    ERROR = "error"


class CapabilityState(str, Enum):
    """Legacy aggregate state retained for existing UI and callers."""

    PROPOSED = "proposed"
    INVESTIGATING = "investigating"
    VERIFIED = "verified"
    UNAVAILABLE = "unavailable"
    RESTRICTED = "restricted"
    NOT_IMPLEMENTED = "not_implemented"


class UserAvailabilityState(str, Enum):
    UNKNOWN = "unknown"
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    CONDITIONAL = "conditional"


class TechnicalAccessState(str, Enum):
    UNKNOWN = "unknown"
    NOT_IMPLEMENTED = "not_implemented"
    PROPOSED = "proposed"
    IMPLEMENTED_UNVERIFIED = "implemented_unverified"
    VERIFIED = "verified"
    TEMPORARILY_UNAVAILABLE = "temporarily_unavailable"
    UNSUPPORTED = "unsupported"
    ERROR = "error"


class AuthorizationState(str, Enum):
    UNKNOWN = "unknown"
    ALLOWED = "allowed"
    REQUIRES_HUMAN_APPROVAL = "requires_human_approval"
    RESTRICTED = "restricted"
    EXPIRED = "expired"


class EvidencePurpose(str, Enum):
    AVAILABILITY = "availability"
    TECHNICAL_ACCESS = "technical_access"
    AUTHORIZATION = "authorization"


class EvidenceValidityState(str, Enum):
    UNATTESTED = "unattested"
    CURRENT = "current"
    STALE = "stale"
    INVALIDATED = "invalidated"
    NOT_YET_VALID = "not_yet_valid"


class EvidenceSource(str, Enum):
    OFFICIAL_DOCUMENTATION = "official_documentation"
    USER_CONFIRMATION = "user_confirmation"
    LOCAL_OBSERVATION = "local_observation"
    SYNTHETIC_TEST = "synthetic_test"
    OFFICIAL_INTEGRATION = "official_integration"
    MANUAL_REVIEW = "manual_review"


class EvidenceSummary(str, Enum):
    AVAILABILITY_CONFIRMED = "availability_confirmed"
    TECHNICAL_CHECK_PASSED = "technical_check_passed"
    AUTHORIZATION_REVIEWED = "authorization_reviewed"
    CHECK_FAILED = "check_failed"
    EVIDENCE_INVALIDATED = "evidence_invalidated"


class EvidenceInvalidationReason(str, Enum):
    VALIDATION_WITHDRAWN = "validation_withdrawn"
    ACCOUNT_CONTEXT_CHANGED = "account_context_changed"
    APPLICATION_CHANGED = "application_changed"
    PLAN_CHANGED = "plan_changed"
    REGION_CHANGED = "region_changed"
    ACCESS_MECHANISM_CHANGED = "access_mechanism_changed"
    ADAPTER_CONTRACT_CHANGED = "adapter_contract_changed"
    CAPABILITY_DEFINITION_CHANGED = "capability_definition_changed"
    POLICY_CHANGED = "policy_changed"
    SUPERSEDED = "superseded"


class AccessMechanism(str, Enum):
    CATALOG_ONLY = "catalog_only"
    NATIVE_FEATURE = "native_feature"
    OFFICIAL_API = "official_api"
    OFFICIAL_MCP = "official_mcp"
    UI_AUTOMATION = "ui_automation"
    MSAA = "msaa"
    PLAYWRIGHT_ISOLATED = "playwright_isolated"
    VISUAL_SUPERVISED = "visual_supervised"
    MANUAL_ASSISTED = "manual_assisted"


@dataclass(frozen=True)
class EnvironmentObservation:
    surface: Surface
    surface_available: EvidenceState = EvidenceState.UNKNOWN
    installed: EvidenceState = EvidenceState.UNKNOWN
    runtime: EnvironmentState = EnvironmentState.UNKNOWN
    window: EvidenceState = EvidenceState.UNKNOWN
    authentication: EnvironmentState = EnvironmentState.UNKNOWN
    integration: EnvironmentState = EnvironmentState.UNKNOWN
    version: str | None = None
    browser: str | None = None
    controlled_context: EvidenceState = EvidenceState.UNKNOWN
    checked_at: datetime | None = None
    evidence: str = ""
    error: str | None = None
    discovery_state: DiscoveryState | None = None
    process_state: DiscoveryState | None = None
    window_state: DiscoveryState | None = None
    executable_name: str | None = None
    window_class: str | None = None
    application_build: str | None = None

    def __post_init__(self) -> None:
        if type(self.surface) is not Surface:
            raise TypeError("Environment surface must use the declared Surface enum")
        enum_fields = (
            (self.surface_available, EvidenceState), (self.installed, EvidenceState),
            (self.runtime, EnvironmentState), (self.window, EvidenceState),
            (self.authentication, EnvironmentState), (self.integration, EnvironmentState),
            (self.controlled_context, EvidenceState),
        )
        if any(type(value) is not expected for value, expected in enum_fields):
            raise TypeError("Environment states must use the declared enums")
        discovery_fields = (self.discovery_state, self.process_state, self.window_state)
        if any(value is not None and type(value) is not DiscoveryState for value in discovery_fields):
            raise TypeError("Discovery states must use DiscoveryState or None when not queried")
        specified = tuple(value is not None for value in discovery_fields)
        if any(specified) and not all(specified):
            raise ValueError("General, process, and window discovery states must be supplied together")
        optional_text = (self.version, self.executable_name, self.window_class, self.application_build, self.error)
        if any(value is not None and type(value) is not str for value in optional_text):
            raise TypeError("Environment metadata must be plain text or None")
        if self.executable_name is not None and (
            "/" in self.executable_name or "\\" in self.executable_name or self.executable_name in (".", "..")
        ):
            raise ValueError("Executable metadata must contain only a basename")
        if all(specified):
            if self.surface is not Surface.DESKTOP:
                raise ValueError("Process/window discovery states are valid only for the Desktop surface")
            if self.discovery_state is DiscoveryState.FOUND:
                if (self.process_state is not DiscoveryState.FOUND
                        or self.window_state is not DiscoveryState.FOUND
                        or not self.executable_name):
                    raise ValueError("FOUND requires a matching process, window, and executable")
            elif self.discovery_state is DiscoveryState.NOT_FOUND:
                if any(value in (DiscoveryState.ERROR, DiscoveryState.INDETERMINATE)
                       for value in (self.process_state, self.window_state)):
                    raise ValueError("NOT_FOUND requires completed process and window queries")
                if self.executable_name is not None:
                    raise ValueError("NOT_FOUND cannot include a matched executable")
            elif self.discovery_state is DiscoveryState.INDETERMINATE:
                if DiscoveryState.INDETERMINATE not in (self.process_state, self.window_state):
                    raise ValueError("INDETERMINATE requires an inconclusive process or window query")
                if DiscoveryState.ERROR in (self.process_state, self.window_state):
                    raise ValueError("An identified technical failure must use ERROR")
                if self.executable_name is not None:
                    raise ValueError("INDETERMINATE cannot include a confirmed executable match")
            elif self.discovery_state is DiscoveryState.ERROR:
                if DiscoveryState.ERROR not in (self.process_state, self.window_state):
                    raise ValueError("ERROR requires a technical process or window failure")
                if self.executable_name is not None:
                    raise ValueError("ERROR cannot include a confirmed executable match")
            if self.discovery_state is not DiscoveryState.FOUND and self.window_class is not None:
                raise ValueError("Window class is retained only for a confirmed match")
        if type(self.evidence) is not str:
            raise TypeError("Environment evidence summary must be text")


@dataclass(frozen=True)
class CapabilityDefinition:
    """Provider-specific capability description, independent of account state."""

    capability_id: str
    platform_id: str
    description: str
    definition_version: str = "1.0"
    operation_kind: str = "unspecified"
    limitations: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "limitations", _immutable_tuple(self.limitations, "limitations", str))
        if any(type(value) is not str for value in (
            self.capability_id, self.platform_id, self.description,
            self.definition_version, self.operation_kind,
        )):
            raise TypeError("Capability definition text fields must be plain strings")
        if not self.capability_id.strip() or not self.platform_id.strip() or not self.definition_version.strip():
            raise ValueError("Capability identifiers and definition version must be non-empty")


@dataclass(frozen=True)
class EvidenceRecord:
    """A time-bounded claim tied to the exact context in which it was checked."""

    evidence_id: str
    platform_id: str
    capability_id: str
    surface: Surface
    purpose: EvidencePurpose
    source: EvidenceSource
    mechanism: AccessMechanism
    result: bool
    summary: EvidenceSummary
    checked_at: datetime
    valid_until: datetime
    definition_version: str
    application_version: str | None = None
    application_id: str | None = None
    application_build: str | None = None
    account_context_id: str | None = None
    plan_claim: str | None = None
    region: str | None = None
    adapter_contract_version: str | None = None
    reference: str | None = None
    invalidated_at: datetime | None = None
    invalidation_reason: EvidenceInvalidationReason | None = None
    attested_at_utc: datetime | None = None
    attested_at_monotonic: float | None = None
    expires_at_monotonic: float | None = None
    invalidation_reasons: tuple[EvidenceInvalidationReason, ...] = ()

    def __post_init__(self) -> None:
        reasons = _immutable_tuple(
            self.invalidation_reasons, "invalidation_reasons", EvidenceInvalidationReason
        )
        object.__setattr__(self, "invalidation_reasons", reasons)
        enum_fields = (
            (self.surface, Surface), (self.purpose, EvidencePurpose), (self.source, EvidenceSource),
            (self.mechanism, AccessMechanism), (self.summary, EvidenceSummary),
        )
        if any(type(value) is not expected for value, expected in enum_fields):
            raise ValueError("Evidence purpose and source must use declared enums")
        required_text = (
            self.evidence_id, self.platform_id, self.capability_id, self.definition_version,
        )
        optional_text = (
            self.application_version, self.application_id, self.application_build,
            self.account_context_id, self.plan_claim, self.region,
            self.adapter_contract_version, self.reference,
        )
        if any(type(value) is not str for value in required_text) or any(
            value is not None and type(value) is not str for value in optional_text
        ):
            raise TypeError("Evidence identifiers and context values must be plain strings")
        if type(self.result) is not bool:
            raise ValueError("Evidence result must be boolean")
        if not self.evidence_id.strip() or not self.platform_id.strip() or not self.capability_id.strip():
            raise ValueError("Evidence identifiers must be non-empty")
        if not isinstance(self.result, bool):
            raise ValueError("Evidence result must be boolean")
        for value in (self.checked_at, self.valid_until, self.invalidated_at):
            if value is not None and type(value) is not datetime:
                raise TypeError("Evidence timestamps must be canonical datetime values")
            if value is not None and value.utcoffset() is None:
                raise ValueError("Evidence timestamps must include a timezone")
        if self.valid_until <= self.checked_at:
            raise ValueError("Evidence validity must end after it was checked")
        if self.invalidated_at is not None and self.invalidation_reason is None:
            raise ValueError("Invalidated evidence must include a reason")
        if self.invalidation_reason is not None and type(self.invalidation_reason) is not EvidenceInvalidationReason:
            raise ValueError("Evidence invalidation reason must use a declared enum")
        if self.invalidated_at is None and (self.invalidation_reason is not None or self.invalidation_reasons):
            raise ValueError("Invalidation reasons require an invalidation timestamp")
        if self.invalidated_at is not None:
            reasons = self.invalidation_reasons or (self.invalidation_reason,)
            if reasons[0] is not self.invalidation_reason:
                raise ValueError("Primary invalidation reason must be the first recorded reason")
            object.__setattr__(self, "invalidation_reasons", tuple(reasons))
        monotonic_values = (self.attested_at_monotonic, self.expires_at_monotonic)
        if (self.attested_at_utc is None) != (self.attested_at_monotonic is None) or (
            self.attested_at_utc is None
        ) != (self.expires_at_monotonic is None):
            raise ValueError("Evidence attestation timestamps must be recorded together")
        if self.attested_at_utc is not None:
            if type(self.attested_at_utc) is not datetime:
                raise TypeError("Attestation time must be a canonical datetime value")
            if self.attested_at_utc.utcoffset() is None:
                raise ValueError("Attestation UTC time must include a timezone")
        if any(value is not None and type(value) not in (int, float) for value in monotonic_values):
            raise TypeError("Attestation monotonic times must be numeric")
        if any(value is not None and not math.isfinite(value) for value in monotonic_values):
            raise ValueError("Attestation monotonic times must be finite")
        if (self.attested_at_monotonic is not None
                and self.expires_at_monotonic <= self.attested_at_monotonic):
            raise ValueError("Monotonic expiry must follow the attestation instant")
        if self.attested_at_utc is not None and not (
            self.checked_at <= self.attested_at_utc < self.valid_until
        ):
            raise ValueError("Attestation must occur inside the evidence UTC validity window")
        successful_summary = {
            EvidencePurpose.AVAILABILITY: EvidenceSummary.AVAILABILITY_CONFIRMED,
            EvidencePurpose.TECHNICAL_ACCESS: EvidenceSummary.TECHNICAL_CHECK_PASSED,
            EvidencePurpose.AUTHORIZATION: EvidenceSummary.AUTHORIZATION_REVIEWED,
        }[self.purpose]
        if self.result and self.summary is not successful_summary:
            raise ValueError("Successful evidence summary must match its purpose")
        if not self.result and self.summary not in (
            EvidenceSummary.CHECK_FAILED, EvidenceSummary.EVIDENCE_INVALIDATED,
        ):
            raise ValueError("Failed evidence must use a failure summary")
        if self.summary is EvidenceSummary.EVIDENCE_INVALIDATED and self.invalidated_at is None:
            raise ValueError("Invalidated summary requires an invalidation timestamp")
        if self.account_context_id is not None:
            try:
                if str(UUID(self.account_context_id)) != self.account_context_id.lower():
                    raise ValueError
            except (ValueError, AttributeError, TypeError) as error:
                raise ValueError("Account context must be an opaque UUID, not personal account data") from error
        if self.plan_claim is not None and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,47}", self.plan_claim):
            raise ValueError("Plan claim must be a short normalized label")
        if self.region is not None and not re.fullmatch(r"[A-Z]{2}", self.region):
            raise ValueError("Region must be a two-letter uppercase region code")
        if self.reference is not None and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", self.reference):
            raise ValueError("Evidence reference must be a short local documentation key")
        for label, value in (("application_id", self.application_id),
                             ("application_version", self.application_version),
                             ("application_build", self.application_build),
                             ("definition_version", self.definition_version),
                             ("adapter_contract_version", self.adapter_contract_version)):
            if value is not None and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,47}", value):
                raise ValueError(f"{label} must be a short normalized identifier")

    def source_compatible_with_purpose(self) -> bool:
        if self.purpose is EvidencePurpose.TECHNICAL_ACCESS and self.mechanism in (
            AccessMechanism.CATALOG_ONLY, AccessMechanism.MANUAL_ASSISTED,
        ):
            return False
        allowed_sources = {
            EvidencePurpose.AVAILABILITY: {
                EvidenceSource.USER_CONFIRMATION, EvidenceSource.OFFICIAL_INTEGRATION,
            },
            EvidencePurpose.TECHNICAL_ACCESS: {
                EvidenceSource.SYNTHETIC_TEST, EvidenceSource.OFFICIAL_INTEGRATION,
            },
            EvidencePurpose.AUTHORIZATION: {
                EvidenceSource.OFFICIAL_DOCUMENTATION, EvidenceSource.OFFICIAL_INTEGRATION,
                EvidenceSource.MANUAL_REVIEW,
            },
        }
        return self.source in allowed_sources[self.purpose]

    def _validity_state_at(self, now: ClockReading) -> EvidenceValidityState:
        if type(now) is not ClockReading:
            raise TypeError("Evidence evaluation requires a canonical ClockReading")
        if self.invalidated_at is not None:
            return EvidenceValidityState.INVALIDATED
        if self.attested_at_monotonic is None or self.expires_at_monotonic is None:
            return EvidenceValidityState.UNATTESTED
        if now.monotonic < self.attested_at_monotonic:
            return EvidenceValidityState.NOT_YET_VALID
        if now.monotonic >= self.expires_at_monotonic:
            return EvidenceValidityState.STALE
        return EvidenceValidityState.CURRENT

    def _is_current_for(self, capability: "Capability", now: ClockReading) -> bool:
        if type(capability) is not Capability or type(now) is not ClockReading:
            return False
        return (
            self.result
            and self.source_compatible_with_purpose()
            and self._validity_state_at(now) is EvidenceValidityState.CURRENT
            and self.platform_id == capability.platform_id
            and self.capability_id == capability.capability_id
            and self.definition_version == capability.definition_version
            and self.surface is capability.surface
            and self.application_id == capability.application_id
            and self.application_version == capability.application_version
            and self.application_build == capability.application_build
            and self.account_context_id == capability.account_context_id
            and self.plan_claim == capability.plan_claim
            and self.region == capability.region
            and self.mechanism is capability.access_mechanism
            and self.adapter_contract_version == capability.adapter_contract_version
        )


@dataclass(frozen=True)
class Capability:
    """Contextual assessment; legacy fields remain for source compatibility."""

    capability_id: str
    platform_id: str
    surface: Surface
    description: str
    state: CapabilityState = CapabilityState.PROPOSED
    evidence: str = ""
    checked_at: datetime | None = None
    limitations: tuple[str, ...] = ()
    requirements: tuple[str, ...] = ()
    user_availability: UserAvailabilityState = UserAvailabilityState.UNKNOWN
    technical_access: TechnicalAccessState = TechnicalAccessState.PROPOSED
    authorization: AuthorizationState = AuthorizationState.UNKNOWN
    application_id: str | None = None
    application_version: str | None = None
    application_build: str | None = None
    account_context_id: str | None = None
    plan_claim: str | None = None
    plan_claim_source: EvidenceSource | None = None
    region: str | None = None
    access_mechanism: AccessMechanism | None = None
    adapter_contract_version: str | None = None
    definition_version: str = "1.0"
    evidence_records: tuple[EvidenceRecord, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "limitations", _immutable_tuple(self.limitations, "limitations", str))
        object.__setattr__(self, "requirements", _immutable_tuple(self.requirements, "requirements", str))
        object.__setattr__(
            self, "evidence_records", _immutable_tuple(self.evidence_records, "evidence_records", EvidenceRecord)
        )
        if any(type(value) is not str for value in (
            self.capability_id, self.platform_id, self.description, self.evidence, self.definition_version,
        )):
            raise TypeError("Capability text fields must be plain strings")
        if self.checked_at is not None and type(self.checked_at) is not datetime:
            raise TypeError("Capability timestamp must be a canonical datetime value")
        if type(self.surface) is not Surface:
            raise TypeError("Capability surface must use the declared Surface enum")
        enum_fields = (
            (self.state, CapabilityState), (self.user_availability, UserAvailabilityState),
            (self.technical_access, TechnicalAccessState), (self.authorization, AuthorizationState),
        )
        if any(type(value) is not expected for value, expected in enum_fields):
            raise TypeError("Capability states must use the declared enums")
        optional_enums = (
            (self.plan_claim_source, EvidenceSource), (self.access_mechanism, AccessMechanism),
        )
        if any(value is not None and type(value) is not expected for value, expected in optional_enums):
            raise TypeError("Capability context enums must use the declared enums")
        optional_text = (
            self.application_id, self.application_version, self.application_build,
            self.account_context_id, self.plan_claim, self.region, self.adapter_contract_version,
        )
        if any(value is not None and type(value) is not str for value in optional_text):
            raise TypeError("Capability context values must be plain strings")
        if self.plan_claim_source is not None and type(self.plan_claim_source) is not EvidenceSource:
            raise ValueError("Plan claim source is descriptive metadata, not a free-form value")
        if self.account_context_id is not None:
            try:
                if str(UUID(self.account_context_id)) != self.account_context_id.lower():
                    raise ValueError
            except (ValueError, AttributeError, TypeError) as error:
                raise ValueError("Account context must be an opaque UUID, not personal account data") from error
        if self.plan_claim is not None and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,47}", self.plan_claim):
            raise ValueError("Plan claim must be a short normalized label")
        if self.region is not None and not re.fullmatch(r"[A-Z]{2}", self.region):
            raise ValueError("Region must be a two-letter uppercase region code")
        for label, value in (("application_id", self.application_id),
                             ("application_version", self.application_version),
                             ("application_build", self.application_build),
                             ("definition_version", self.definition_version),
                             ("adapter_contract_version", self.adapter_contract_version)):
            if value is not None and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,47}", value):
                raise ValueError(f"{label} must be a short normalized identifier")

@dataclass(frozen=True)
class PlatformRecord:
    platform_id: str
    display_name: str
    adapter: object
    environments: Mapping[Surface, EnvironmentObservation] = field(default_factory=dict)
    capabilities: tuple[Capability, ...] = ()

    def __post_init__(self) -> None:
        if type(self.platform_id) is not str or type(self.display_name) is not str:
            raise TypeError("Platform identifiers and display names must be plain strings")
        if not isinstance(self.environments, Mapping):
            raise TypeError("Platform environments must be a mapping")
        environments = dict(self.environments)
        if any(not isinstance(key, Surface) or not isinstance(value, EnvironmentObservation)
               for key, value in environments.items()):
            raise TypeError("Platform environments must map surfaces to observations")
        object.__setattr__(self, "environments", MappingProxyType(environments))
        object.__setattr__(self, "capabilities", _immutable_tuple(self.capabilities, "capabilities", Capability))
