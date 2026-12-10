from __future__ import annotations

import re
from typing import Any

from remediation.actions import ActionType, RemediationAction


_K8S_NAME_PATTERN = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")
_FORBIDDEN_PATCH_KEYS = {"hostnetwork", "hostpid", "hostipc", "privileged", "hostpath"}


def is_valid_k8s_name(value: str) -> bool:
    if not isinstance(value, str):
        return False
    stripped = value.strip()
    if not stripped or len(stripped) > 253:
        return False
    return bool(_K8S_NAME_PATTERN.match(stripped))


def _contains_forbidden_keys(obj: Any) -> str | None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in _FORBIDDEN_PATCH_KEYS:
                return str(k)
            found = _contains_forbidden_keys(v)
            if found:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _contains_forbidden_keys(item)
            if found:
                return found
    return None


class SafetyPolicyProvider:
    """
    Production safety policy validating namespaces, resource identifiers,
    scale bounds, and patch allowlists before remediation execution.
    """

    def __init__(
        self,
        *,
        protected_namespaces: set[str] | None = None,
        allowed_namespaces: set[str] | None = None,
        max_replicas: int = 50,
    ) -> None:
        self.protected_namespaces = (
            protected_namespaces
            if protected_namespaces is not None
            else {"kube-system", "kube-public", "kube-node-lease"}
        )
        self.allowed_namespaces = allowed_namespaces or set()
        self.max_replicas = max_replicas

    def evaluate(
        self,
        action: RemediationAction,
        requester: str,
    ) -> tuple[bool, str]:
        ns = action.namespace.strip()
        name = action.resource_name.strip()

        if not is_valid_k8s_name(ns):
            return False, f"Invalid Kubernetes namespace '{ns}'."
        if not is_valid_k8s_name(name):
            return False, f"Invalid Kubernetes resource name '{name}'."

        if ns in self.protected_namespaces:
            return False, f"Remediation in protected namespace '{ns}' is blocked by policy."
        if self.allowed_namespaces and ns not in self.allowed_namespaces:
            return False, f"Namespace '{ns}' is not in the allowed remediation scope."

        if action.action_type is ActionType.SCALE:
            replicas = action.parameters.get("replicas")
            if not isinstance(replicas, int) or isinstance(replicas, bool):
                return False, "Scale action requires an integer 'replicas' parameter."
            if replicas < 0 or replicas > self.max_replicas:
                return (
                    False,
                    f"Scale replicas ({replicas}) must be between 0 and {self.max_replicas}.",
                )

        if action.action_type is ActionType.PATCH:
            patch = action.parameters.get("patch")
            if not isinstance(patch, dict) or not patch:
                return False, "Patch action requires a non-empty dictionary 'patch'."
            forbidden = _contains_forbidden_keys(patch)
            if forbidden:
                return False, f"Patch contains forbidden security-sensitive field '{forbidden}'."

        return True, "Action satisfies safety policy."

    def validate(
        self,
        action: RemediationAction,
        requester: str,
    ) -> bool:
        allowed, _ = self.evaluate(action, requester)
        return allowed


def build_rollback_guidance(
    action: RemediationAction,
    before_state: dict[str, Any] | None = None,
) -> str:
    kind = action.resource_type.value
    ns = action.namespace
    name = action.resource_name

    if action.action_type is ActionType.SCALE:
        prev = (before_state or {}).get("replicas")
        if isinstance(prev, int):
            return f"kubectl scale {kind}/{name} -n {ns} --replicas={prev}"
        return f"kubectl scale {kind}/{name} -n {ns} --replicas=<previous-count>"

    if action.action_type is ActionType.ROLLBACK:
        return f"kubectl rollout status {kind}/{name} -n {ns}"

    if action.action_type is ActionType.PATCH:
        return f"kubectl rollout undo {kind}/{name} -n {ns}"

    return f"kubectl rollout status {kind}/{name} -n {ns}"
