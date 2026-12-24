"""Extensible central registry of platform and capability metadata."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field, fields, replace
from functools import wraps
import logging
from threading import RLock
from typing import Callable, Iterable, Iterator

from pluribus.intelligences.models import (
    Capability, CapabilityDefinition, CapabilityState, EnvironmentObservation,
    ClockReading, EvidenceInvalidationReason, EvidencePurpose, EvidenceRecord,
    PlatformRecord, Surface, TechnicalAccessState, system_clock,
)
from pluribus.intelligences.contracts import IntelligenceAdapter
from pluribus.intelligences.registry import build_adapters

logger = logging.getLogger(__name__)


class ClockIntegrityError(RuntimeError):
    """Raised when the catalog cannot safely establish a temporal snapshot."""


class _SnapshotLifecycle:
    __slots__ = ("_active",)

    def __init__(self) -> None:
        self._active = True

    @property
    def active(self) -> bool:
        return self._active

    def close(self) -> None:
        self._active = False


@dataclass(frozen=True, slots=True)
class _AuthorizationSnapshot:
    """Structural catalog view scoped to one active authorization guard."""

    _catalog: "PlatformCatalog" = field(repr=False, compare=False)
    _lifecycle: _SnapshotLifecycle = field(repr=False, compare=False)

    def _ensure_active(self) -> None:
        if not self._lifecycle.active:
            raise RuntimeError("Authorization snapshot is no longer active")

    @property
    def usable(self) -> bool:
        self._ensure_active()
        return True

    def capability(self, requested: Capability) -> Capability | None:
        self._ensure_active()
        if type(requested) is not Capability:
            return None
        authoritative = self._catalog._lookup_capability(
            requested.platform_id, requested.capability_id, requested.surface
        )
        return authoritative if authoritative == requested else None

    def records(self) -> tuple[PlatformRecord, ...]:
        """Return catalog records while the caller holds this active guard."""
        self._ensure_active()
        return tuple(self._catalog._records.values())

    def _close(self) -> None:
        self._lifecycle.close()


@dataclass(frozen=True, slots=True)
class _AuthorizationEvaluation:
    """Single-decision temporal view, valid only inside its classification guard."""

    _snapshot: _AuthorizationSnapshot = field(repr=False, compare=False)
    _reading: ClockReading = field(repr=False)
    _usable: bool
    _lifecycle: _SnapshotLifecycle = field(repr=False, compare=False)

    def _ensure_active(self) -> None:
        self._snapshot._ensure_active()
        if not self._lifecycle.active:
            raise RuntimeError("Authorization evaluation is no longer active")

    @property
    def usable(self) -> bool:
        self._ensure_active()
        return self._usable

    def capability(self, requested: Capability) -> Capability | None:
        self._ensure_active()
        return self._snapshot.capability(requested)

    def _matches_attested_record(self, key: tuple[str, str, Surface, str],
                                 record: EvidenceRecord) -> bool:
        self._ensure_active()
        if type(record) is not EvidenceRecord:
            return False
        catalog = self._snapshot._catalog
        return catalog._attested_evidence.get(key) == record

    def has_current_evidence(self, capability: Capability, purpose: EvidencePurpose) -> bool:
        self._ensure_active()
        if type(capability) is not Capability or type(purpose) is not EvidencePurpose or not self._usable:
            return False
        catalog = self._snapshot._catalog
        authoritative = catalog._lookup_capability(
            capability.platform_id, capability.capability_id, capability.surface
        )
        if authoritative is not capability:
            return False
        for item in capability.evidence_records:
            key = (capability.platform_id, capability.capability_id, capability.surface, item.evidence_id)
            if (self._matches_attested_record(key, item)
                    and item.purpose is purpose
                    and item._is_current_for(capability, self._reading)):
                return True
        return False

    def _close(self) -> None:
        self._lifecycle.close()


def _catalog_locked(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return wrapped


class PlatformCatalog:
    """In-memory catalog; new platform registrations do not change core logic."""

    def __init__(self, trusted_validators: Iterable[str] = (),
                 clock: Callable[[], ClockReading] | None = None) -> None:
        self._lock = RLock()
        self._clock = clock or system_clock
        self._last_monotonic: float | None = None
        self._clock_regression_count = 0
        self._clock_compromised = False
        self._records: dict[str, PlatformRecord] = {}
        self._definitions: dict[tuple[str, str], CapabilityDefinition] = {}
        self._trusted_validators = frozenset(trusted_validators)
        self._attested_evidence: dict[tuple[str, str, Surface, str], EvidenceRecord] = {}
        self._active_snapshots: set[int] = set()
        # Environment scans may finish out of order. Generations are reserved
        # before scanning and compared per platform/surface at the write point.
        self._environment_generation = 0
        self._environment_applied_generation: dict[tuple[str, Surface], int] = {}

    @contextmanager
    def authorization_guard(self) -> Iterator[_AuthorizationSnapshot]:
        """Hold the catalog lock and issue a structural snapshot for this guard."""
        with self._lock:
            snapshot = _AuthorizationSnapshot(self, _SnapshotLifecycle())
            snapshot_id = id(snapshot)
            self._active_snapshots.add(snapshot_id)
            try:
                yield snapshot
            finally:
                snapshot._close()
                self._active_snapshots.discard(snapshot_id)

    @contextmanager
    def _classification_guard(self, snapshot: _AuthorizationSnapshot) -> Iterator[_AuthorizationEvaluation | None]:
        """Read the clock once and hold the catalog lock through one decision."""
        with self._lock:
            if not self._owns_active_snapshot(snapshot):
                yield None
                return
            reading, usable = self._read_clock()
            evaluation = _AuthorizationEvaluation(snapshot, reading, usable, _SnapshotLifecycle())
            try:
                yield evaluation
            finally:
                evaluation._close()

    @_catalog_locked
    def _owns_active_snapshot(self, snapshot: object) -> bool:
        return (
            type(snapshot) is _AuthorizationSnapshot
            and snapshot._catalog is self
            and id(snapshot) in self._active_snapshots
        )

    def _read_clock(self) -> tuple[ClockReading, bool]:
        try:
            reading = self._clock()
        except ClockIntegrityError:
            logger.exception("Catalog clock reported an integrity failure")
            raise
        except OSError as error:
            logger.error("Catalog clock provider failed: %s", type(error).__name__, exc_info=True)
            raise ClockIntegrityError("Catalog clock provider is unavailable") from error
        if type(reading) is not ClockReading:
            logger.error("Catalog clock provider returned an invalid reading type")
            raise ClockIntegrityError("Catalog clock must return a ClockReading")
        if self._clock_compromised:
            logger.error("Catalog clock remains compromised after a monotonic regression")
            return reading, False
        if self._last_monotonic is not None and reading.monotonic < self._last_monotonic:
            self._clock_regression_count += 1
            self._clock_compromised = True
            logger.error(
                "Catalog monotonic clock regressed: previous=%r current=%r count=%d",
                self._last_monotonic, reading.monotonic, self._clock_regression_count,
            )
            return reading, False
        self._last_monotonic = reading.monotonic
        return reading, True

    def _read_valid_clock(self) -> ClockReading:
        reading, usable = self._read_clock()
        if not usable:
            raise ClockIntegrityError("Catalog clock is unusable; refusing to timestamp a catalog mutation")
        return reading

    def _lookup_capability(self, platform_id: str, capability_id: str,
                           surface: Surface) -> Capability | None:
        record = self._records.get(platform_id)
        if record is None:
            return None
        return next((item for item in record.capabilities
                     if item.capability_id == capability_id and item.surface is surface), None)

    def _all_evidence_ids(self) -> set[str]:
        return {
            evidence.evidence_id
            for record in self._records.values()
            for capability in record.capabilities
            for evidence in capability.evidence_records
        }

    @staticmethod
    def _snapshot_evidence(evidence: EvidenceRecord) -> EvidenceRecord:
        if type(evidence) is not EvidenceRecord:
            raise TypeError("Evidence must be an exact EvidenceRecord instance")
        values = {item.name: getattr(evidence, item.name) for item in fields(EvidenceRecord)}
        values["invalidation_reasons"] = tuple(evidence.invalidation_reasons)
        return EvidenceRecord(**values)

    @classmethod
    def _snapshot_capability(cls, capability: Capability) -> Capability:
        if type(capability) is not Capability:
            raise TypeError("Capability must be an exact Capability instance")
        evidence = tuple(cls._snapshot_evidence(item) for item in capability.evidence_records)
        values = {item.name: getattr(capability, item.name) for item in fields(Capability)}
        values.update(
            limitations=tuple(capability.limitations),
            requirements=tuple(capability.requirements),
            evidence_records=evidence,
        )
        return Capability(**values)

    @staticmethod
    def _snapshot_definition(definition: CapabilityDefinition) -> CapabilityDefinition:
        if type(definition) is not CapabilityDefinition:
            raise TypeError("Capability definition must be an exact CapabilityDefinition instance")
        values = {item.name: getattr(definition, item.name) for item in fields(CapabilityDefinition)}
        values["limitations"] = tuple(definition.limitations)
        return CapabilityDefinition(**values)

    def _validate_new_evidence(self, items: Iterable[EvidenceRecord], capability: Capability) -> None:
        seen = self._all_evidence_ids()
        for evidence in items:
            if type(evidence) is not EvidenceRecord:
                raise TypeError("Capability evidence must contain exact EvidenceRecord instances")
            if evidence.evidence_id in seen:
                raise ValueError(f"Evidence ID already exists in the catalog: {evidence.evidence_id}")
            seen.add(evidence.evidence_id)
            if (evidence.attested_at_utc is not None or evidence.attested_at_monotonic is not None
                    or evidence.expires_at_monotonic is not None):
                raise ValueError("New evidence cannot supply catalog attestation metadata")
            if evidence.invalidated_at is not None or evidence.invalidation_reason is not None or evidence.invalidation_reasons:
                raise ValueError("New evidence cannot arrive with invalidation metadata")
            expected = {
                "platform_id": capability.platform_id,
                "capability_id": capability.capability_id,
                "surface": capability.surface,
                "definition_version": capability.definition_version,
                "application_id": capability.application_id,
                "application_version": capability.application_version,
                "application_build": capability.application_build,
                "account_context_id": capability.account_context_id,
                "plan_claim": capability.plan_claim,
                "region": capability.region,
                "mechanism": capability.access_mechanism,
                "adapter_contract_version": capability.adapter_contract_version,
            }
            if any(getattr(evidence, name) != value for name, value in expected.items()):
                raise ValueError("New evidence does not match the complete capability context")
            if not evidence.source_compatible_with_purpose():
                raise ValueError("Evidence source or mechanism is incompatible with its purpose")

    @staticmethod
    def _context_invalidation_reasons(current: Capability, updated: Capability,
                                      changed_purposes: set[EvidencePurpose]) -> tuple[EvidenceInvalidationReason, ...]:
        changed_fields = {
            "definition_version": EvidenceInvalidationReason.CAPABILITY_DEFINITION_CHANGED,
            "account_context_id": EvidenceInvalidationReason.ACCOUNT_CONTEXT_CHANGED,
            "application_id": EvidenceInvalidationReason.APPLICATION_CHANGED,
            "application_version": EvidenceInvalidationReason.APPLICATION_CHANGED,
            "application_build": EvidenceInvalidationReason.APPLICATION_CHANGED,
            "plan_claim": EvidenceInvalidationReason.PLAN_CHANGED,
            "region": EvidenceInvalidationReason.REGION_CHANGED,
            "access_mechanism": EvidenceInvalidationReason.ACCESS_MECHANISM_CHANGED,
            "adapter_contract_version": EvidenceInvalidationReason.ADAPTER_CONTRACT_CHANGED,
        }
        priority = (
            EvidenceInvalidationReason.CAPABILITY_DEFINITION_CHANGED,
            EvidenceInvalidationReason.ACCOUNT_CONTEXT_CHANGED,
            EvidenceInvalidationReason.APPLICATION_CHANGED,
            EvidenceInvalidationReason.PLAN_CHANGED,
            EvidenceInvalidationReason.REGION_CHANGED,
            EvidenceInvalidationReason.ACCESS_MECHANISM_CHANGED,
            EvidenceInvalidationReason.ADAPTER_CONTRACT_CHANGED,
            EvidenceInvalidationReason.POLICY_CHANGED,
        )
        found = {
            reason for name, reason in changed_fields.items()
            if getattr(current, name) != getattr(updated, name)
        }
        if changed_purposes:
            found.add(EvidenceInvalidationReason.POLICY_CHANGED)
        return tuple(reason for reason in priority if reason in found)

    @_catalog_locked
    def register(self, record: PlatformRecord) -> None:
        if type(record) is not PlatformRecord:
            raise TypeError("Platform record must be an exact PlatformRecord instance")
        if record.platform_id in self._records:
            raise ValueError(f"Platform already registered: {record.platform_id}")
        if record.adapter.config.platform_id != record.platform_id:
            raise ValueError("Platform record and adapter IDs must match")
        if record.capabilities:
            raise ValueError("Register platform records without capabilities; use register_capability()")
        self._records[record.platform_id] = PlatformRecord(
            record.platform_id, record.display_name, record.adapter,
            dict(record.environments), tuple(record.capabilities),
        )

    @_catalog_locked
    def get(self, platform_id: str) -> PlatformRecord:
        return self._records[platform_id]

    @_catalog_locked
    def get_capability(self, platform_id: str, capability_id: str, surface: Surface) -> Capability:
        record = self.get(platform_id)
        return next(item for item in record.capabilities
                    if item.capability_id == capability_id and item.surface is surface)

    @_catalog_locked
    def definitions_for(self, platform_id: str) -> tuple[CapabilityDefinition, ...]:
        return tuple(item for (owner, _), item in self._definitions.items() if owner == platform_id)

    @_catalog_locked
    def get_definition(self, platform_id: str, capability_id: str) -> CapabilityDefinition:
        return self._definitions[(platform_id, capability_id)]

    @_catalog_locked
    def register_definition(self, definition: CapabilityDefinition) -> None:
        definition = self._snapshot_definition(definition)
        if definition.platform_id not in self._records:
            raise KeyError(f"Platform not registered: {definition.platform_id}")
        key = (definition.platform_id, definition.capability_id)
        if key in self._definitions:
            raise ValueError(f"Capability definition already registered: {key}")
        self._definitions[key] = definition

    @_catalog_locked
    def all(self) -> tuple[PlatformRecord, ...]:
        return tuple(self._records.values())

    @_catalog_locked
    def begin_environment_refresh(self) -> int:
        """Reserve an ordering token before doing slow environmental discovery."""
        self._environment_generation += 1
        return self._environment_generation

    @_catalog_locked
    def update_environment(self, platform_id: str, observation: EnvironmentObservation,
                           generation: int | None = None) -> bool:
        if type(observation) is not EnvironmentObservation:
            raise TypeError("Environment observation must be an exact EnvironmentObservation instance")
        if generation is not None and (type(generation) is not int or generation < 1):
            raise ValueError("Environment generation must be a positive integer")
        record = self.get(platform_id)
        key = (platform_id, observation.surface)
        if generation is None:
            self._environment_generation += 1
            generation = self._environment_generation
        else:
            self._environment_generation = max(self._environment_generation, generation)
        if generation < self._environment_applied_generation.get(key, 0):
            return False
        environments = dict(record.environments)
        environments[observation.surface] = observation
        self._records[platform_id] = PlatformRecord(
            record.platform_id, record.display_name, record.adapter, environments, record.capabilities
        )
        self._environment_applied_generation[key] = generation
        return True

    @_catalog_locked
    def register_capability(self, capability: Capability) -> None:
        capability = self._snapshot_capability(capability)
        record = self.get(capability.platform_id)
        definition = self._definitions.get((capability.platform_id, capability.capability_id))
        if definition is None:
            raise KeyError(f"Capability definition not registered: {capability.capability_id}")
        if capability.definition_version != definition.definition_version:
            raise ValueError("Capability assessment must use the registered definition version")
        if capability.description != definition.description:
            raise ValueError("Capability assessment description must match its registered definition")
        if any(item.capability_id == capability.capability_id and item.surface is capability.surface
               for item in record.capabilities):
            raise ValueError(f"Capability already registered: {capability.capability_id}/{capability.surface.value}")
        self._validate_new_evidence(capability.evidence_records, capability)
        self._records[capability.platform_id] = PlatformRecord(
            record.platform_id, record.display_name, record.adapter, record.environments,
            record.capabilities + (capability,),
        )
    @_catalog_locked
    def update_capability(self, capability: Capability) -> None:
        capability = self._snapshot_capability(capability)
        record = self.get(capability.platform_id)
        definition = self._definitions.get((capability.platform_id, capability.capability_id))
        if definition is None or capability.definition_version != definition.definition_version:
            raise ValueError("Capability assessment must use the registered definition version")
        if capability.description != definition.description:
            raise ValueError("Capability description changes require a new registered definition version")
        current = next((item for item in record.capabilities
                        if item.capability_id == capability.capability_id and item.surface is capability.surface), None)
        if current is None:
            raise KeyError(f"Capability not registered: {capability.capability_id}/{capability.surface.value}")
        context_fields = (
            "application_id", "application_version", "application_build", "account_context_id",
            "plan_claim", "region", "access_mechanism", "adapter_contract_version", "definition_version",
        )
        context_changed = any(getattr(current, name) != getattr(capability, name) for name in context_fields)
        changed_purposes = set()
        if current.user_availability is not capability.user_availability:
            changed_purposes.add(EvidencePurpose.AVAILABILITY)
        if current.technical_access is not capability.technical_access:
            changed_purposes.add(EvidencePurpose.TECHNICAL_ACCESS)
        if current.authorization is not capability.authorization:
            changed_purposes.add(EvidencePurpose.AUTHORIZATION)
        if current.state is not capability.state:
            # The legacy aggregate state still participates in PolicyGate. A
            # state transition therefore invalidates every claim used by it.
            changed_purposes.update(EvidencePurpose)
        if len(capability.evidence_records) < len(current.evidence_records) or (
            capability.evidence_records[:len(current.evidence_records)] != current.evidence_records
        ):
            raise ValueError("Capability updates cannot remove or rewrite evidence history")
        if (context_changed or changed_purposes) and len(capability.evidence_records) != len(current.evidence_records):
            raise ValueError("Context/state changes and evidence additions must be separate updates")
        appended = capability.evidence_records[len(current.evidence_records):]
        if context_changed or changed_purposes:
            reasons = self._context_invalidation_reasons(current, capability, changed_purposes)
            reason = reasons[0]
            active_records = [item for item in current.evidence_records
                              if item.invalidated_at is None
                              and (context_changed or item.purpose in changed_purposes)]
            invalidated_at = self._read_valid_clock().utc if active_records else None
            invalidated = []
            for evidence in current.evidence_records:
                should_invalidate = context_changed or evidence.purpose in changed_purposes
                if should_invalidate and evidence.invalidated_at is None:
                    evidence = replace(evidence, invalidated_at=invalidated_at,
                                       invalidation_reason=reason, invalidation_reasons=reasons)
                if should_invalidate:
                    self._attested_evidence.pop((evidence.platform_id, evidence.capability_id,
                                                 evidence.surface, evidence.evidence_id), None)
                invalidated.append(evidence)
            capability = replace(capability, evidence_records=tuple(invalidated))
            self._replace_capability(capability)
            return
        self._validate_new_evidence(appended, capability)
        self._replace_capability(capability)

    @_catalog_locked
    def _replace_capability(self, capability: Capability) -> None:
        capability = self._snapshot_capability(capability)
        record = self.get(capability.platform_id)
        updated = tuple(
            capability if item.capability_id == capability.capability_id and item.surface is capability.surface else item
            for item in record.capabilities
        )
        if all(item is not capability for item in updated):
            raise KeyError(f"Capability not registered: {capability.capability_id}/{capability.surface.value}")
        self._records[capability.platform_id] = PlatformRecord(
            record.platform_id, record.display_name, record.adapter, record.environments, updated
        )

    @_catalog_locked
    def record_evidence(self, evidence: EvidenceRecord) -> None:
        evidence = self._snapshot_evidence(evidence)
        record = self.get(evidence.platform_id)
        capability = next((item for item in record.capabilities
                           if item.capability_id == evidence.capability_id and item.surface is evidence.surface), None)
        if capability is None:
            raise KeyError(f"Capability assessment not registered: {evidence.capability_id}/{evidence.surface.value}")
        self._validate_new_evidence((evidence,), capability)
        self.update_capability(replace(capability, evidence_records=capability.evidence_records + (evidence,)))

    @_catalog_locked
    def _attest_evidence(self, platform_id: str, capability_id: str, surface: Surface,
                         evidence_id: str, validator_id: str) -> None:
        """Mark evidence as validated by a trusted in-process validator; source labels alone are not proof."""
        if validator_id not in self._trusted_validators:
            raise PermissionError("Evidence validator is not trusted by this catalog")
        capability = self.get_capability(platform_id, capability_id, surface)
        evidence = next((item for item in capability.evidence_records if item.evidence_id == evidence_id), None)
        if evidence is None:
            raise KeyError(f"Evidence not registered: {evidence_id}")
        if type(evidence) is not EvidenceRecord:
            raise TypeError("Only canonical EvidenceRecord instances can be attested")
        occurrences = sum(
            item.evidence_id == evidence_id
            for record in self._records.values()
            for registered in record.capabilities
            for item in registered.evidence_records
        )
        if occurrences != 1:
            raise ValueError("Evidence ID must be globally unique before attestation")
        if not evidence.source_compatible_with_purpose():
            raise ValueError("Evidence source is incompatible with its stated purpose")
        reading, usable = self._read_clock()
        if not usable:
            raise ClockIntegrityError("Cannot attest evidence after a monotonic clock regression")
        if evidence.attested_at_utc is not None:
            raise ValueError("Evidence already carries an attestation timestamp")
        if not evidence.checked_at <= reading.utc < evidence.valid_until:
            raise ValueError("Evidence is outside its UTC validity window")
        remaining_seconds = (evidence.valid_until - reading.utc).total_seconds()
        attested = replace(
            evidence,
            attested_at_utc=reading.utc,
            attested_at_monotonic=reading.monotonic,
            expires_at_monotonic=reading.monotonic + remaining_seconds,
        )
        if not attested._is_current_for(capability, reading):
            raise ValueError("Only current evidence matching the complete assessment context can be attested")
        updated_evidence = tuple(attested if item.evidence_id == evidence_id else item
                                 for item in capability.evidence_records)
        self._replace_capability(replace(capability, evidence_records=updated_evidence))
        self._attested_evidence[(platform_id, capability_id, surface, evidence_id)] = attested

    @_catalog_locked
    def has_current_evidence(self, capability: Capability, purpose: EvidencePurpose) -> bool:
        """Public convenience query; resolves the authoritative record and clock internally."""
        with self.authorization_guard() as snapshot:
            with self._classification_guard(snapshot) as evaluation:
                if evaluation is None:
                    return False
                authoritative = evaluation.capability(capability)
                return bool(
                    authoritative is not None
                    and evaluation.has_current_evidence(authoritative, purpose)
                )

    @_catalog_locked
    def invalidate_evidence(self, platform_id: str, capability_id: str, surface: Surface,
                            evidence_id: str, reason: EvidenceInvalidationReason) -> EvidenceRecord:
        """Invalidate an evidence item without deleting its audit trail."""
        if type(reason) is not EvidenceInvalidationReason:
            raise TypeError("reason must be an EvidenceInvalidationReason")
        record = self.get(platform_id)
        capability = next((item for item in record.capabilities
                           if item.capability_id == capability_id and item.surface is surface), None)
        if capability is None:
            raise KeyError(f"Capability assessment not registered: {capability_id}/{surface.value}")
        evidence_items = list(capability.evidence_records)
        for index, item in enumerate(evidence_items):
            if item.evidence_id == evidence_id:
                if item.invalidated_at is not None:
                    return item
                invalidated = replace(item, invalidated_at=self._read_valid_clock().utc,
                                      invalidation_reason=reason, invalidation_reasons=(reason,))
                evidence_items[index] = invalidated
                self._replace_capability(replace(capability, evidence_records=tuple(evidence_items)))
                self._attested_evidence.pop((platform_id, capability_id, surface, evidence_id), None)
                return invalidated
        raise KeyError(f"Evidence not registered: {evidence_id}")

    @_catalog_locked
    def update_definition(self, definition: CapabilityDefinition) -> None:
        """Update a definition and invalidate all assessments based on its previous version."""
        definition = self._snapshot_definition(definition)
        key = (definition.platform_id, definition.capability_id)
        previous = self._definitions.get(key)
        if previous is None:
            raise KeyError(f"Capability definition not registered: {key}")
        if definition == previous:
            raise ValueError("Capability definition is unchanged")
        if definition.definition_version == previous.definition_version:
            raise ValueError("A changed definition must use a new definition_version")
        active_records = [item for capability in self.get(definition.platform_id).capabilities
                          if capability.capability_id == definition.capability_id
                          for item in capability.evidence_records if item.invalidated_at is None]
        changed_at = self._read_valid_clock().utc if active_records else None
        self._definitions[key] = definition
        record = self.get(definition.platform_id)
        for capability in record.capabilities:
            if capability.capability_id != definition.capability_id:
                continue
            invalidated = tuple(
                replace(item, invalidated_at=changed_at,
                        invalidation_reason=EvidenceInvalidationReason.CAPABILITY_DEFINITION_CHANGED,
                        invalidation_reasons=(EvidenceInvalidationReason.CAPABILITY_DEFINITION_CHANGED,))
                if item.invalidated_at is None else item
                for item in capability.evidence_records
            )
            for item in capability.evidence_records:
                self._attested_evidence.pop((item.platform_id, item.capability_id, item.surface, item.evidence_id), None)
            updated = replace(capability, description=definition.description,
                              definition_version=definition.definition_version,
                              evidence_records=invalidated)
            self._replace_capability(updated)


COMMON_CAPABILITY_DEFINITIONS = (
    ("conversation", "Conversação"),
)

PLATFORM_CAPABILITY_DEFINITIONS = {
    "chatgpt": (
        ("file_analysis", "Análise de arquivos"), ("web_search", "Pesquisa na Web"),
        ("projects", "Projetos"), ("work", "Work"), ("codex", "Codex"),
        ("native_tools", "Ferramentas próprias da plataforma"),
    ),
    "claude": (
        ("file_analysis", "Análise de arquivos"), ("projects", "Projetos"),
        ("advanced_reasoning", "Recursos avançados de raciocínio"), ("cowork", "Cowork"),
        ("computer_use", "Computer Use"), ("local_mcp", "Servidores MCP locais"),
    ),
    "gemini": (
        ("file_analysis", "Análise de arquivos"), ("web_search", "Pesquisa na Web"),
        ("multimodal", "Recursos multimodais"), ("workspace_extensions", "Extensões do Workspace"),
    ),
    "muse": (
        ("file_analysis", "Análise de arquivos"), ("multimodal", "Recursos multimodais"),
        ("persistent_context", "Contexto persistente"), ("browser_tools", "Ferramentas de navegação"),
        ("connectors", "Conectores"),
    ),
}

# Backward-compatible alias for callers that used the former generic list.
CAPABILITY_DEFINITIONS = COMMON_CAPABILITY_DEFINITIONS


def build_platform_catalog(adapters: Iterable[IntelligenceAdapter] | None = None) -> PlatformCatalog:
    catalog = PlatformCatalog()
    for adapter in adapters if adapters is not None else build_adapters():
        platform_id = adapter.config.platform_id
        catalog.register(PlatformRecord(platform_id, adapter.config.display_name, adapter))
        definitions = COMMON_CAPABILITY_DEFINITIONS + PLATFORM_CAPABILITY_DEFINITIONS.get(platform_id, ())
        for capability_id, description in definitions:
            catalog.register_definition(CapabilityDefinition(capability_id, platform_id, description))
        for surface in Surface:
            for capability_id, description in definitions:
                catalog.register_capability(Capability(
                    capability_id=capability_id,
                    platform_id=platform_id,
                    surface=surface,
                    description=description,
                    state=CapabilityState.PROPOSED,
                    technical_access=TechnicalAccessState.PROPOSED,
                    definition_version=catalog.get_definition(platform_id, capability_id).definition_version,
                    limitations=("Ainda não investigada nesta superfície.",),
                    requirements=("Evidência técnica e análise das condições aplicáveis.",),
                ))
    return catalog
