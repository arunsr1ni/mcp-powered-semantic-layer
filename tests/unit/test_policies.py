"""
Unit tests for src/policies.py — the four Unity AI Gateway policy stubs.

These are the Python reference implementations of the UC SQL functions
that would guard every MCP call at the gateway. They must be tested
without any Databricks dependency so CI can catch authoring regressions
(e.g. an intern loosening the PII regex) in every PR.

Each policy returns PolicyResult(allowed: bool, reason: str). The
`evaluate()` orchestrator returns the first denial or (True, "") on pass.
"""

import pytest
from src.policies import (
    PolicyResult,
    evaluate,
    policy_certification_required,
    policy_cross_region_isolation,
    policy_high_volume_throttle,
    policy_revenue_read_access,
)


# ── policy_revenue_read_access ────────────────────────────────────────────
class TestRevenueReadAccess:
    def test_finance_group_allowed(self):
        actor = {"groups": ["finance", "employees"]}
        ctx = {"sql": "SELECT * FROM gold_revenue"}
        assert policy_revenue_read_access(actor, ctx).allowed is True

    def test_data_consumers_group_allowed(self):
        actor = {"groups": ["data-consumers"]}
        ctx = {"sql": "SELECT customer_state, SUM(total_revenue) FROM gold_revenue"}
        assert policy_revenue_read_access(actor, ctx).allowed is True

    def test_unauthorised_group_denied_with_reason(self):
        actor = {"groups": ["marketing"]}
        ctx = {"sql": "SELECT total_revenue FROM gold_revenue"}
        r = policy_revenue_read_access(actor, ctx)
        assert r.allowed is False
        assert "marketing" in r.reason

    def test_pii_column_always_blocked(self):
        """
        Invariant: PII columns must be blocked regardless of the caller's
        role. Even an explicitly-authorized group (finance, data-consumers)
        cannot filter on customer_unique_id.

        (Previously the policy allowed authorized groups to bypass the PII
        check — first-match-wins ordering bug. Fix: PII check runs first.)
        """
        pii_sql = {
            "sql": "SELECT total_revenue FROM gold_revenue "
                   "JOIN customers ON gold_revenue.customer_id = customers.customer_id "
                   "WHERE customer_unique_id = 'abc123'"
        }
        # Finance (authorized) + PII → blocked
        actor_finance = {"groups": ["finance"]}
        r = policy_revenue_read_access(actor_finance, pii_sql)
        assert r.allowed is False, (
            f"finance + PII should be blocked; got allowed={r.allowed}, reason={r.reason!r}"
        )
        assert "PII" in r.reason

        # Marketing (unauthorised) + PII → also blocked, PII wins for reason
        actor_marketing = {"groups": ["marketing"]}
        r2 = policy_revenue_read_access(actor_marketing, pii_sql)
        assert r2.allowed is False
        assert "PII" in r2.reason

        # data-consumers (authorized) + PII → also blocked
        actor_data = {"groups": ["data-consumers"]}
        r3 = policy_revenue_read_access(actor_data, pii_sql)
        assert r3.allowed is False
        assert "PII" in r3.reason

    @pytest.mark.parametrize(
        "pii_column",
        ["customer_unique_id", "customer_zip_code_prefix", "seller_zip_code_prefix"],
    )
    def test_every_pii_column_blocked_even_for_finance(self, pii_column):
        """Each column in _PII_COLUMNS must independently trigger the block."""
        actor = {"groups": ["finance"]}
        ctx = {"sql": f"SELECT * FROM customers WHERE {pii_column} = 'x'"}
        r = policy_revenue_read_access(actor, ctx)
        assert r.allowed is False, f"{pii_column} should be blocked, got allowed=True"
        assert pii_column in r.reason

    def test_no_pii_no_role_match_still_denied_for_wrong_reason(self):
        """Sanity: absence of PII doesn't grant access on its own."""
        actor = {"groups": ["random-group"]}
        ctx = {"sql": "SELECT total_revenue FROM gold_revenue"}
        r = policy_revenue_read_access(actor, ctx)
        assert r.allowed is False
        assert "PII" not in r.reason  # denied for role, not PII
        assert "random-group" in r.reason


# ── policy_cross_region_isolation ─────────────────────────────────────────
class TestCrossRegionIsolation:
    def test_eu_actor_querying_apac_data_blocked(self):
        actor = {"region": "EU"}
        ctx = {"sql": "SELECT total_revenue FROM gold_revenue WHERE customer_state='APAC'"}
        r = policy_cross_region_isolation(actor, ctx)
        assert r.allowed is False
        assert "EU" in r.reason

    def test_eu_actor_querying_global_data_allowed(self):
        actor = {"region": "EU"}
        ctx = {"sql": "SELECT * FROM gold_revenue"}
        assert policy_cross_region_isolation(actor, ctx).allowed is True

    def test_na_actor_can_query_apac(self):
        actor = {"region": "NA"}
        ctx = {"sql": "SELECT total_revenue FROM gold_revenue WHERE customer_state='APAC'"}
        assert policy_cross_region_isolation(actor, ctx).allowed is True


# ── policy_high_volume_throttle ───────────────────────────────────────────
class TestHighVolumeThrottle:
    def test_under_1000_calls_allowed(self):
        actor = {"calls_last_hour": 500}
        assert policy_high_volume_throttle(actor, {}).allowed is True

    def test_exactly_1000_calls_allowed(self):
        actor = {"calls_last_hour": 1000}
        assert policy_high_volume_throttle(actor, {}).allowed is True

    def test_over_1000_calls_blocked(self):
        actor = {"calls_last_hour": 1001}
        r = policy_high_volume_throttle(actor, {})
        assert r.allowed is False
        assert "Rate limit" in r.reason

    def test_missing_attribute_treated_as_zero(self):
        """No calls_last_hour recorded → assume zero, allow."""
        actor = {}
        assert policy_high_volume_throttle(actor, {}).allowed is True


# ── policy_certification_required ─────────────────────────────────────────
class TestCertificationRequired:
    def test_experimental_for_production_blocked(self):
        ctx = {
            "target_metric_certification": "experimental",
            "use_case": "production-reporting",
        }
        r = policy_certification_required({}, ctx)
        assert r.allowed is False
        assert "xperimental" in r.reason.lower()  # case-insensitive

    def test_experimental_for_exploratory_allowed(self):
        ctx = {
            "target_metric_certification": "experimental",
            "use_case": "exploratory",
        }
        assert policy_certification_required({}, ctx).allowed is True

    def test_authoritative_for_production_allowed(self):
        ctx = {
            "target_metric_certification": "authoritative",
            "use_case": "production-reporting",
        }
        assert policy_certification_required({}, ctx).allowed is True

    def test_missing_context_allowed_by_default(self):
        """If neither key is in the context, policy is a no-op."""
        assert policy_certification_required({}, {}).allowed is True


# ── evaluate orchestrator ─────────────────────────────────────────────────
class TestEvaluate:
    def test_all_policies_pass(self):
        actor = {"groups": ["finance"], "region": "EU", "calls_last_hour": 10}
        ctx = {
            "sql": "SELECT total_revenue FROM gold_revenue",
            "target_metric_certification": "authoritative",
            "use_case": "production-reporting",
        }
        r = evaluate(actor, ctx)
        assert r.allowed is True
        assert r.reason == ""

    def test_first_denial_wins(self):
        """When multiple policies would deny, the first one's reason is shown."""
        actor = {
            "groups": ["marketing"],       # fails policy_revenue_read_access
            "region": "EU",
            "calls_last_hour": 5000,        # fails policy_high_volume_throttle
        }
        ctx = {
            "sql": "SELECT total_revenue FROM gold_revenue WHERE customer_state='APAC'",
            "target_metric_certification": "experimental",
            "use_case": "production-reporting",
        }
        r = evaluate(actor, ctx)
        assert r.allowed is False
        # The first policy evaluated is policy_revenue_read_access
        assert "marketing" in r.reason or "not permitted" in r.reason

    def test_returns_policy_result(self):
        """The return value is itself a PolicyResult dataclass."""
        r = evaluate({"groups": ["finance"]}, {"sql": "SELECT 1"})
        assert isinstance(r, PolicyResult)


# ── Dataclass sanity ──────────────────────────────────────────────────────
def test_policy_result_is_frozen():
    r = PolicyResult(True, "ok")
    with pytest.raises(AttributeError):
        r.allowed = False  # type: ignore[misc]
