from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum
from urllib.parse import urlparse

from .config import Settings
from .tools import Tool


class RiskTier(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


@dataclass(frozen=True)
class CapabilityPolicy:
    action: str
    capability: str
    risk_tier: RiskTier
    default_approval_required: bool
    allow_auto_preauth: bool
    description: str


@dataclass(frozen=True)
class ActionDecision:
    approval_required: bool
    reason: str


@dataclass(frozen=True)
class PolicyEvaluation:
    approval_required: bool
    reason: str
    action: str
    capability: str
    risk_tier: RiskTier
    preauthorized: bool

    def to_audit_dict(self) -> dict[str, object]:
        return {
            "action": self.action,
            "capability": self.capability,
            "risk_tier": self.risk_tier.value,
            "approval_required": self.approval_required,
            "preauthorized": self.preauthorized,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class ModelLocalityDecision:
    allowed: bool
    local_only_enforced: bool
    is_local: bool
    host: str
    reason: str


LOCAL_AI_HOSTS: frozenset[str] = frozenset(
    {"localhost", "127.0.0.1", "::1", "host.docker.internal"}
)


POLICY_REGISTRY: dict[str, CapabilityPolicy] = {
    "read": CapabilityPolicy(
        action="read",
        capability="browser.read",
        risk_tier=RiskTier.LOW,
        default_approval_required=False,
        allow_auto_preauth=False,
        description="Read-only page inspection and content extraction.",
    ),
    "navigate": CapabilityPolicy(
        action="navigate",
        capability="browser.navigate",
        risk_tier=RiskTier.LOW,
        default_approval_required=False,
        allow_auto_preauth=False,
        description="Navigate browser tab to an allowed URL.",
    ),
    "screenshot": CapabilityPolicy(
        action="screenshot",
        capability="browser.observe",
        risk_tier=RiskTier.LOW,
        default_approval_required=False,
        allow_auto_preauth=False,
        description="Capture screenshot or DOM snapshot evidence.",
    ),
    "fill": CapabilityPolicy(
        action="fill",
        capability="browser.form_input",
        risk_tier=RiskTier.MEDIUM,
        default_approval_required=True,
        allow_auto_preauth=True,
        description="Populate form text inputs; may be preauthorized in server config.",
    ),
    "select": CapabilityPolicy(
        action="select",
        capability="browser.form_input",
        risk_tier=RiskTier.MEDIUM,
        default_approval_required=True,
        allow_auto_preauth=True,
        description="Select form dropdown option; may be preauthorized in server config.",
    ),
    "click": CapabilityPolicy(
        action="click",
        capability="browser.interact",
        risk_tier=RiskTier.HIGH,
        default_approval_required=True,
        allow_auto_preauth=False,
        description="Interactive click that may trigger state changes.",
    ),
    "submit": CapabilityPolicy(
        action="submit",
        capability="browser.external_effect",
        risk_tier=RiskTier.HIGH,
        default_approval_required=True,
        allow_auto_preauth=False,
        description="Form submission causing an external side effect.",
    ),
    "upload": CapabilityPolicy(
        action="upload",
        capability="browser.external_effect",
        risk_tier=RiskTier.HIGH,
        default_approval_required=True,
        allow_auto_preauth=False,
        description="Upload local files to a remote web destination.",
    ),
    "auth": CapabilityPolicy(
        action="auth",
        capability="account.credentials",
        risk_tier=RiskTier.CRITICAL,
        default_approval_required=True,
        allow_auto_preauth=False,
        description="Authentication or account credential action.",
    ),
    "delegate": CapabilityPolicy(
        action="delegate",
        capability="a2a.remote_delegate",
        risk_tier=RiskTier.CRITICAL,
        default_approval_required=True,
        allow_auto_preauth=False,
        description="Remote A2A peer delegation requiring explicit owner approval.",
    ),
    "delete": CapabilityPolicy(
        action="delete",
        capability="state.destructive",
        risk_tier=RiskTier.CRITICAL,
        default_approval_required=True,
        allow_auto_preauth=False,
        description="Destructive deletion action.",
    ),
}


def lookup_capability_policy(action: str) -> CapabilityPolicy:
    """Return the registered policy for ``action``, failing closed for unknown actions."""
    normalized = (action or "").strip().lower()
    if normalized in POLICY_REGISTRY:
        return POLICY_REGISTRY[normalized]
    return CapabilityPolicy(
        action=normalized or "unknown",
        capability="unregistered.action",
        risk_tier=RiskTier.CRITICAL,
        default_approval_required=True,
        allow_auto_preauth=False,
        description="Unregistered action fails closed and requires explicit owner approval.",
    )


def evaluate_policy(settings: Settings, mode: str, tool: Tool) -> PolicyEvaluation:
    """Evaluate capability risk and owner approval gate for a tool invocation."""
    cap = lookup_capability_policy(tool.action)
    if not tool.approval:
        return PolicyEvaluation(
            approval_required=False,
            reason="Read, navigation or local preparation.",
            action=tool.action,
            capability=cap.capability,
            risk_tier=cap.risk_tier,
            preauthorized=False,
        )
    if (
        mode == "auto"
        and cap.allow_auto_preauth
        and tool.action in {"fill", "select"}
        and tool.action in settings.auto_browser_actions
    ):
        return PolicyEvaluation(
            approval_required=False,
            reason="Owner preauthorized this form action in server configuration.",
            action=tool.action,
            capability=cap.capability,
            risk_tier=cap.risk_tier,
            preauthorized=True,
        )
    return PolicyEvaluation(
        approval_required=True,
        reason="Account actions and remote delegation require an exact owner decision.",
        action=tool.action,
        capability=cap.capability,
        risk_tier=cap.risk_tier,
        preauthorized=False,
    )


def action_policy(settings: Settings, mode: str, tool: Tool) -> ActionDecision:
    """Only terminal-configured capabilities can relax a gate; model arguments cannot."""
    evaluation = evaluate_policy(settings, mode, tool)
    return ActionDecision(evaluation.approval_required, evaluation.reason)


def is_local_ai_url(base_url: str) -> bool:
    """Return True iff ``base_url`` targets an approved local loopback/docker AI runtime."""
    raw = (base_url or "").strip()
    if not raw:
        return False
    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"}:
        return False
    host = (parsed.hostname or "").strip().lower()
    return host in LOCAL_AI_HOSTS


def _env_local_ai_only() -> bool:
    val = os.environ.get("CLOUDBROWSER_AI_LOCAL_ONLY", "").strip().lower()
    return val in {"1", "true", "yes", "on"}


def check_model_locality(
    settings: Settings,
    *,
    base_url: str | None = None,
    local_only: bool | None = None,
) -> ModelLocalityDecision:
    """Enforce model locality safeguards against remote AI egress in local GGUF mode."""
    target_url = (base_url if base_url is not None else settings.ai_base_url) or ""
    enforced = (
        local_only
        if local_only is not None
        else bool(getattr(settings, "ai_local_only", False) or _env_local_ai_only())
    )
    parsed = urlparse(target_url.strip())
    host = (parsed.hostname or "").strip().lower()
    local = is_local_ai_url(target_url)

    if not target_url.strip():
        return ModelLocalityDecision(
            allowed=not enforced,
            local_only_enforced=enforced,
            is_local=False,
            host="",
            reason="AI base URL is empty; local-only mode fails closed."
            if enforced
            else "AI base URL is unset.",
        )

    if enforced and not local:
        return ModelLocalityDecision(
            allowed=False,
            local_only_enforced=True,
            is_local=False,
            host=host,
            reason=f"Blocked remote AI egress to '{host or target_url}' while local-only model safeguard is active.",
        )

    return ModelLocalityDecision(
        allowed=True,
        local_only_enforced=enforced,
        is_local=local,
        host=host,
        reason="Local AI runtime verified." if local else "Remote AI endpoint permitted (local-only not enforced).",
    )
class ActionDecision:
    approval_required: bool
    reason: str


def action_policy(settings: Settings, mode: str, tool: Tool) -> ActionDecision:
    """Only terminal-configured capabilities can relax a gate; model arguments cannot."""
    if not tool.approval:
        return ActionDecision(False, "Read, navigation or local preparation.")
    if mode == "auto" and tool.action in {"fill", "select"} and tool.action in settings.auto_browser_actions:
        return ActionDecision(False, "Owner preauthorized this form action in server configuration.")
    return ActionDecision(True, "Account actions and remote delegation require an exact owner decision.")
