"""v5.0 P0-B governance contracts: operator preflight, structured audit, recovery state."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from .config import Settings
from .policy import POLICY_REGISTRY, RiskTier, check_model_locality


class RecoveryState(str, Enum):
    PENDING_RECONCILIATION = "pending_reconciliation"
    RESUMABLE = "resumable"
    REQUIRES_OPERATOR = "requires_operator"
    TERMINAL_SAFE = "terminal_safe"
    DEAD_LETTER = "dead_letter"


class ExternalEffectStatus(str, Enum):
    NONE = "none"
    UNKNOWN = "unknown"
    CONFIRMED = "confirmed"
    COMPENSATED = "compensated"


_TERMINAL_JOB_STATES: frozenset[str] = frozenset({"completed", "cancelled", "failed"})
_ACTIVE_RECOVERABLE_STATES: frozenset[str] = frozenset({"queued", "running", "paused", "waiting_approval"})


@dataclass(frozen=True)
class RecoveryContract:
    job_id: str
    previous_status: str
    recovery_state: RecoveryState
    effect_status: ExternalEffectStatus
    resumable: bool
    requires_operator: bool
    retry_count: int
    max_retries: int
    reason: str
    correlation_id: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "previous_status": self.previous_status,
            "recovery_state": self.recovery_state.value,
            "effect_status": self.effect_status.value,
            "resumable": self.resumable,
            "requires_operator": self.requires_operator,
            "retry_count": self.retry_count,
            "max_retries": self.max_retries,
            "reason": self.reason,
            "correlation_id": self.correlation_id,
        }


def evaluate_recovery_contract(
    *,
    job_id: str,
    status: str,
    effect_status: ExternalEffectStatus | str = ExternalEffectStatus.NONE,
    retry_count: int = 0,
    max_retries: int = 3,
    correlation_id: str | None = None,
) -> RecoveryContract:
    """Compute the fail-closed v5.0 recovery contract for an interrupted job."""
    corr = correlation_id or str(uuid.uuid4())
    norm_status = (status or "").strip().lower()
    try:
        eff = (
            effect_status
            if isinstance(effect_status, ExternalEffectStatus)
            else ExternalEffectStatus(str(effect_status).strip().lower())
        )
    except ValueError:
        eff = ExternalEffectStatus.UNKNOWN

    if norm_status in _TERMINAL_JOB_STATES:
        return RecoveryContract(
            job_id=job_id,
            previous_status=norm_status,
            recovery_state=RecoveryState.TERMINAL_SAFE,
            effect_status=eff,
            resumable=False,
            requires_operator=False,
            retry_count=retry_count,
            max_retries=max_retries,
            reason=f"Job is already in terminal state '{norm_status}'.",
            correlation_id=corr,
        )

    if eff == ExternalEffectStatus.UNKNOWN:
        return RecoveryContract(
            job_id=job_id,
            previous_status=norm_status or "unknown",
            recovery_state=RecoveryState.REQUIRES_OPERATOR,
            effect_status=eff,
            resumable=False,
            requires_operator=True,
            retry_count=retry_count,
            max_retries=max_retries,
            reason="External side-effect outcome is unknown; automatic replay is blocked.",
            correlation_id=corr,
        )

    if retry_count >= max_retries:
        return RecoveryContract(
            job_id=job_id,
            previous_status=norm_status or "unknown",
            recovery_state=RecoveryState.DEAD_LETTER,
            effect_status=eff,
            resumable=False,
            requires_operator=True,
            retry_count=retry_count,
            max_retries=max_retries,
            reason=f"Retry budget exhausted ({retry_count}/{max_retries}); moved to dead-letter for operator review.",
            correlation_id=corr,
        )

    if norm_status in _ACTIVE_RECOVERABLE_STATES:
        return RecoveryContract(
            job_id=job_id,
            previous_status=norm_status,
            recovery_state=RecoveryState.RESUMABLE,
            effect_status=eff,
            resumable=True,
            requires_operator=False,
            retry_count=retry_count,
            max_retries=max_retries,
            reason=f"Job in '{norm_status}' state with '{eff.value}' effect status is safely resumable.",
            correlation_id=corr,
        )

    return RecoveryContract(
        job_id=job_id,
        previous_status=norm_status or "unknown",
        recovery_state=RecoveryState.REQUIRES_OPERATOR,
        effect_status=eff,
        resumable=False,
        requires_operator=True,
        retry_count=retry_count,
        max_retries=max_retries,
        reason=f"Unrecognized job status '{norm_status}'; failing closed for operator inspection.",
        correlation_id=corr,
    )


@dataclass(frozen=True)
class AuditEvent:
    event_id: str
    correlation_id: str
    timestamp: str
    actor: str
    action: str
    capability: str
    risk_tier: RiskTier
    decision: str
    reason: str
    job_id: str | None = None
    project_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "correlation_id": self.correlation_id,
            "timestamp": self.timestamp,
            "actor": self.actor,
            "action": self.action,
            "capability": self.capability,
            "risk_tier": self.risk_tier.value,
            "decision": self.decision,
            "reason": self.reason,
            "job_id": self.job_id,
            "project_id": self.project_id,
            "metadata": dict(self.metadata),
        }


def build_audit_event(
    *,
    actor: str,
    action: str,
    capability: str,
    risk_tier: RiskTier,
    decision: str,
    reason: str,
    correlation_id: str | None = None,
    job_id: str | None = None,
    project_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> AuditEvent:
    """Create a structured, correlation-ID-bound governance audit event."""
    return AuditEvent(
        event_id=str(uuid.uuid4()),
        correlation_id=correlation_id or str(uuid.uuid4()),
        timestamp=datetime.now(timezone.utc).isoformat(),
        actor=actor,
        action=action,
        capability=capability,
        risk_tier=risk_tier,
        decision=decision,
        reason=reason,
        job_id=job_id,
        project_id=project_id,
        metadata=dict(metadata or {}),
    )


@dataclass(frozen=True)
class PreflightCheck:
    name: str
    ok: bool
    severity: str
    detail: str
    remediation: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "ok": self.ok,
            "severity": self.severity,
            "detail": self.detail,
            "remediation": self.remediation,
        }


@dataclass(frozen=True)
class PreflightReport:
    ok: bool
    checks: tuple[PreflightCheck, ...]
    checked_at: str

    @property
    def blocking_failures(self) -> tuple[PreflightCheck, ...]:
        return tuple(c for c in self.checks if not c.ok and c.severity == "error")

    @property
    def warnings(self) -> tuple[PreflightCheck, ...]:
        return tuple(c for c in self.checks if not c.ok and c.severity == "warning")

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "checked_at": self.checked_at,
            "blocking_failures": [c.to_dict() for c in self.blocking_failures],
            "warnings": [c.to_dict() for c in self.warnings],
            "checks": [c.to_dict() for c in self.checks],
        }


def run_operator_preflight(
    settings: Settings,
    *,
    data_dir: Path | str | None = None,
    local_ai_only: bool | None = None,
) -> PreflightReport:
    """Run fail-closed operator preflight checks before autonomous execution."""
    checks: list[PreflightCheck] = []

    # 1. Settings validation
    try:
        settings.validate()
        checks.append(
            PreflightCheck(
                name="settings_validation",
                ok=True,
                severity="error",
                detail="Settings passed validation.",
            )
        )
    except Exception as exc:
        checks.append(
            PreflightCheck(
                name="settings_validation",
                ok=False,
                severity="error",
                detail=f"Settings validation failed: {exc}",
                remediation="Fix invalid configuration values before starting the operator runtime.",
            )
        )

    # 2. Model locality safeguard
    locality = check_model_locality(settings, local_only=local_ai_only)
    checks.append(
        PreflightCheck(
            name="model_locality",
            ok=locality.allowed,
            severity="error",
            detail=locality.reason,
            remediation=""
            if locality.allowed
            else "Point ai_base_url to a local loopback/Docker GGUF runtime or disable CLOUDBROWSER_AI_LOCAL_ONLY.",
        )
    )

    # 3. Capability/risk policy registry
    registry_ok = len(POLICY_REGISTRY) > 0 and "delegate" in POLICY_REGISTRY
    checks.append(
        PreflightCheck(
            name="policy_registry",
            ok=registry_ok,
            severity="error",
            detail=f"Policy registry loaded with {len(POLICY_REGISTRY)} capability rules.",
            remediation="" if registry_ok else "Restore default capability rules in cloudbrowser/policy.py.",
        )
    )

    # 4. Data directory writability (optional)
    if data_dir is not None:
        p = Path(data_dir)
        writable = p.exists() and p.is_dir()
        if writable:
            try:
                probe = p / f".preflight-{uuid.uuid4().hex}"
                probe.write_text("ok", encoding="utf-8")
                probe.unlink()
            except OSError as exc:
                writable = False
                detail = f"Data directory '{p}' is not writable: {exc}"
            else:
                detail = f"Data directory '{p}' is writable."
        else:
            detail = f"Data directory '{p}' does not exist or is not a directory."
        checks.append(
            PreflightCheck(
                name="storage_writable",
                ok=writable,
                severity="error",
                detail=detail,
                remediation="" if writable else "Ensure the configured data directory exists and is writable.",
            )
        )

    ok = all(c.ok for c in checks if c.severity == "error")
    return PreflightReport(
        ok=ok,
        checks=tuple(checks),
        checked_at=datetime.now(timezone.utc).isoformat(),
    )
