"""Fail-closed policy classification, independent from discovery and UI."""

from __future__ import annotations

from enum import Enum
import logging
from typing import Iterable

from pluribus.intelligences.catalog import (
    ClockIntegrityError, PlatformCatalog, _AuthorizationSnapshot,
)
from pluribus.intelligences.models import (
    AuthorizationState, Capability, CapabilityState, EvidencePurpose,
    TechnicalAccessState, UserAvailabilityState,
)

logger = logging.getLogger(__name__)


class PolicyClass(str, Enum):
    ALLOWED_VALIDATED = "allowed_validated"
    HUMAN_APPROVAL = "human_approval"
    CLARIFICATION_REQUIRED = "clarification_required"
    RESTRICTED = "restricted"
    TECHNICALLY_UNAVAILABLE = "technically_unavailable"


class PolicyGate:
    """Fail-closed operation classifier. No operation is allowed by default."""

    def __init__(self, catalog: PlatformCatalog | None = None) -> None:
        if catalog is not None and type(catalog) is not PlatformCatalog:
            raise TypeError("PolicyGate requires an exact PlatformCatalog instance")
        self._catalog = catalog

    def classify(self, required: Iterable[Capability],
                 explicit_policy: PolicyClass | None = None) -> PolicyClass:
        if explicit_policy is not None and type(explicit_policy) is not PolicyClass:
            raise TypeError("explicit_policy must be a PolicyClass or None")
        if explicit_policy in (PolicyClass.RESTRICTED, PolicyClass.TECHNICALLY_UNAVAILABLE):
            return explicit_policy
        requested = tuple(required)
        if not requested:
            return PolicyClass.CLARIFICATION_REQUIRED
        if any(type(item) is not Capability for item in requested):
            raise TypeError("required items must be exact Capability instances")
        if any(item.authorization in (AuthorizationState.RESTRICTED, AuthorizationState.EXPIRED)
               or item.state is CapabilityState.RESTRICTED for item in requested):
            return PolicyClass.RESTRICTED
        if any(
            item.user_availability is UserAvailabilityState.UNAVAILABLE
            or item.technical_access in (
                TechnicalAccessState.NOT_IMPLEMENTED,
                TechnicalAccessState.TEMPORARILY_UNAVAILABLE,
                TechnicalAccessState.UNSUPPORTED,
            )
            or item.state in (CapabilityState.UNAVAILABLE, CapabilityState.NOT_IMPLEMENTED)
            for item in requested
        ):
            return PolicyClass.TECHNICALLY_UNAVAILABLE
        if self._catalog is None:
            return PolicyClass.CLARIFICATION_REQUIRED
        try:
            with self._catalog.authorization_guard() as snapshot:
                return self.classify_in_snapshot(snapshot, requested, explicit_policy)
        except ClockIntegrityError as error:
            logger.warning("Policy classification blocked by catalog clock failure: %s", type(error).__name__)
            return PolicyClass.CLARIFICATION_REQUIRED

    def classify_in_snapshot(self, snapshot, required: Iterable[Capability],
                             explicit_policy: PolicyClass | None = None) -> PolicyClass:
        """Classify against an active snapshot belonging to this gate's catalog."""
        if explicit_policy is not None and type(explicit_policy) is not PolicyClass:
            raise TypeError("explicit_policy must be a PolicyClass or None")
        if (self._catalog is None or type(snapshot) is not _AuthorizationSnapshot
                or not self._catalog._owns_active_snapshot(snapshot)):
            return PolicyClass.CLARIFICATION_REQUIRED
        requested = tuple(required)
        if not requested:
            return PolicyClass.CLARIFICATION_REQUIRED
        if any(type(item) is not Capability for item in requested):
            raise TypeError("required items must be exact Capability instances")
        if explicit_policy in (PolicyClass.RESTRICTED, PolicyClass.TECHNICALLY_UNAVAILABLE):
            return explicit_policy
        try:
            with self._catalog._classification_guard(snapshot) as evaluation:
                if evaluation is None or not evaluation.usable:
                    return PolicyClass.CLARIFICATION_REQUIRED
                return self._classify_locked(evaluation, requested, explicit_policy)
        except ClockIntegrityError as error:
            logger.warning(
                "Snapshot classification blocked by catalog clock failure: %s",
                type(error).__name__,
            )
            return PolicyClass.CLARIFICATION_REQUIRED

    def _classify_locked(self, snapshot, requested: tuple[Capability, ...],
                         explicit_policy: PolicyClass | None) -> PolicyClass:
        current: list[Capability] = []
        for item in requested:
            authoritative = snapshot.capability(item)
            if authoritative is None:
                return PolicyClass.CLARIFICATION_REQUIRED
            current.append(authoritative)
        required = tuple(current)
        if any(item.authorization in (AuthorizationState.RESTRICTED, AuthorizationState.EXPIRED)
               or item.state is CapabilityState.RESTRICTED for item in required):
            return PolicyClass.RESTRICTED
        if any(
            item.user_availability is UserAvailabilityState.UNAVAILABLE
            or item.technical_access in (
                TechnicalAccessState.NOT_IMPLEMENTED,
                TechnicalAccessState.TEMPORARILY_UNAVAILABLE,
                TechnicalAccessState.UNSUPPORTED,
            )
            or item.state in (CapabilityState.UNAVAILABLE, CapabilityState.NOT_IMPLEMENTED)
            for item in required
        ):
            return PolicyClass.TECHNICALLY_UNAVAILABLE
        if any(
            item.user_availability is not UserAvailabilityState.AVAILABLE
            or not all((item.application_id, item.application_version, item.application_build,
                        item.account_context_id, item.access_mechanism, item.adapter_contract_version,
                        item.definition_version))
            or item.technical_access is not TechnicalAccessState.VERIFIED
            or item.state is not CapabilityState.VERIFIED
            or item.authorization not in (
                AuthorizationState.ALLOWED, AuthorizationState.REQUIRES_HUMAN_APPROVAL,
            )
            or not snapshot.has_current_evidence(item, EvidencePurpose.AVAILABILITY)
            or not snapshot.has_current_evidence(item, EvidencePurpose.TECHNICAL_ACCESS)
            or not snapshot.has_current_evidence(item, EvidencePurpose.AUTHORIZATION)
            for item in required
        ):
            return PolicyClass.CLARIFICATION_REQUIRED
        if any(item.authorization is AuthorizationState.REQUIRES_HUMAN_APPROVAL for item in required):
            return PolicyClass.HUMAN_APPROVAL
        if explicit_policy is PolicyClass.ALLOWED_VALIDATED:
            return explicit_policy
        return explicit_policy or PolicyClass.HUMAN_APPROVAL
