"""PermissionService is the sole current Tool policy decision boundary."""

from src.permissions import PermissionService, ToolPolicy


def test_permission_service_allows_safe_policy():
    result = PermissionService().evaluate(ToolPolicy(read_only=True))
    assert result.decision == "allow"
    assert result.reason == "policy_allows"


def test_permission_service_asks_for_confirmation():
    result = PermissionService().evaluate(ToolPolicy(risk_level="high", requires_confirmation=True))
    assert result.decision == "ask"
    assert result.reason == "approval_required"


def test_persisted_user_decision_overrides_ask_but_not_client_metadata():
    service = PermissionService()
    policy = ToolPolicy(risk_level="high", requires_confirmation=True)
    assert service.evaluate(policy, approved=True).decision == "allow"
    assert service.evaluate(policy, rejected=True).decision == "deny"


def test_tool_policy_has_a_positive_default_execution_timeout():
    policy = ToolPolicy()
    assert policy.timeout_seconds == 30.0
    assert policy.to_dict()["timeout_seconds"] == 30.0


def test_tool_policy_rejects_invalid_execution_timeout():
    try:
        ToolPolicy(timeout_seconds=0)
    except ValueError as exc:
        assert "timeout_seconds" in str(exc)
    else:  # pragma: no cover - assertion makes the contract explicit
        raise AssertionError("invalid timeout should be rejected")
