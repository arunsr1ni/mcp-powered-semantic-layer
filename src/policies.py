"""
Unity AI Gateway service policies — registered as UC SQL functions that
return (allowed: BOOL, reason: STRING). Databricks executes them BEFORE
every MCP tool call, at the gateway layer. This is where row-level
security, PII blocking, rate limiting, and certification enforcement
live. Each function below is a stub with the logic expressed as
pseudocode in the docstring — fill in the concrete SQL when UC
CREATE FUNCTION ... RETURNS (allowed BOOLEAN, reason STRING) syntax
is wired up in notebooks/05_register_uc_functions.py.

These policies are one of the reasons we *don't* replicate governance in
app code — the gateway enforces them regardless of which MCP client
(Claude, Cursor, Agent Bricks) invoked the tool.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class PolicyResult:
    allowed: bool
    reason: str


# ── PII column allow-list (deny-list semantics: any column in this set is
#    unconditionally blocked regardless of caller role). Kept as a single
#    module-level constant so the gateway rules and the UC SQL function
#    implementation stay in lockstep.
#
#    customer_unique_id: the per-customer persistent identifier; exposing
#        it through MCP would let an agent reconstruct individual buyer
#        profiles across orders, violating LGPD/GDPR.
#    customer_zip_code_prefix, seller_zip_code_prefix: 5-digit Brazilian
#        CEPs are coarse but, when combined with other dimensions, can
#        de-anonymise small-towns. Blocked defensively.
_PII_COLUMNS: tuple[str, ...] = (
    "customer_unique_id",
    "customer_zip_code_prefix",
    "seller_zip_code_prefix",
)


# ── Policy 1: PII column blocking ───────────────────────────────────────
def policy_revenue_read_access(actor: dict, context: dict) -> PolicyResult:
    """
    SQL pseudocode (register as UC function):

        CREATE FUNCTION policy_revenue_read_access(actor STRING, context STRING)
        RETURNS (allowed BOOLEAN, reason STRING) AS (
            CASE
                -- PII gate runs FIRST, bypasses every allow-list
                WHEN position('customer_unique_id'       IN context.sql) > 0
                  OR position('customer_zip_code_prefix' IN context.sql) > 0
                  OR position('seller_zip_code_prefix'   IN context.sql) > 0
                  THEN (FALSE, 'PII column is not queryable via MCP')
                -- Role-based access (only evaluated if PII is clean)
                WHEN array_contains(split(actor.groups, ','), 'finance')
                  OR array_contains(split(actor.groups, ','), 'data-consumers')
                  THEN (TRUE, NULL)
                ELSE (FALSE, concat('Group not permitted. actor.groups=',
                                    actor.groups))
            END
        )
    """
    groups = actor.get("groups", [])
    sql = context.get("sql", "")

    # ── PII check runs FIRST, unconditionally ──────────────────────────────
    # The PII gate is absolute: no role, no group, bypasses all other rules.
    # This is the hard invariant of the gateway — a hiring-manager-facing
    # security property that must hold for every call, so we evaluate it
    # before any allow-list check.
    for pii_col in _PII_COLUMNS:
        if pii_col in sql:
            return PolicyResult(
                allowed=False,
                reason=f"PII column {pii_col} is not queryable via MCP",
            )

    # ── Role-based access (only evaluated when PII is clean) ───────────────
    if "finance" in groups or "data-consumers" in groups:
        return PolicyResult(True, "")
    return PolicyResult(False, f"Group {groups} not permitted")


# ── Policy 2: cross-region isolation (GDPR/BaFin-friendly) ──────────────
def policy_cross_region_isolation(actor: dict, context: dict) -> PolicyResult:
    """
    SQL pseudocode:
        WHEN actor.region = 'EU' AND
             position('APAC' IN context.sql) > 0
             AND position('EU' NOT IN context.sql)
        THEN (FALSE, 'EU actor may not query APAC-only data without explicit cross-region approval')
    """
    if actor.get("region") == "EU" and "APAC" in context.get("sql", ""):
        return PolicyResult(False, "Cross-region (EU→APAC) blocked")
    return PolicyResult(True, "")


# ── Policy 3: high-volume throttle ──────────────────────────────────────
def policy_high_volume_throttle(actor: dict, context: dict) -> PolicyResult:
    """
    SQL pseudocode:
        WHEN actor.calls_last_hour > 1000
        THEN (FALSE, concat('Rate limit exceeded: ',
                            cast(actor.calls_last_hour AS STRING), ' calls in last hour'))
    """
    if actor.get("calls_last_hour", 0) > 1000:
        return PolicyResult(False, "Rate limit exceeded")
    return PolicyResult(True, "")


# ── Policy 4: certification-required for production use cases ───────────
def policy_certification_required(actor: dict, context: dict) -> PolicyResult:
    """
    SQL pseudocode:
        WHEN context.target_metric_certification = 'experimental'
             AND context.use_case = 'production-reporting'
        THEN (FALSE, 'Experimental metrics cannot be used for production reporting')
    """
    if (
        context.get("target_metric_certification") == "experimental"
        and context.get("use_case") == "production-reporting"
    ):
        return PolicyResult(False, "Experimental metric blocked for prod reporting")
    return PolicyResult(True, "")


# ── Orchestration (pseudocode — UC gateway evaluates all four) ───────────
def evaluate(actor: dict, context: dict) -> PolicyResult:
    """
    Called conceptually before each MCP tool invocation. The real gateway
    runs these as SQL — this function exists only for local testing.
    """
    for policy in (
        policy_revenue_read_access,
        policy_cross_region_isolation,
        policy_high_volume_throttle,
        policy_certification_required,
    ):
        r = policy(actor, context)
        if not r.allowed:
            return r
    return PolicyResult(True, "")
