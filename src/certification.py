"""
Certification badges — the second of the three gaps this project fills on
top of native Databricks. Agents need to know whether a metric is
"authoritative" (finance-grade, audited), "estimated" (directional), or
"experimental" (data-lake scratch) BEFORE they trust it in a business
decision. Databricks Metric Views store the signal in COMMENT metadata;
this module reads that signal and formats it as a markdown badge the MCP
server appends to every tool response.
"""

from __future__ import annotations
from dataclasses import dataclass
from typing import Any


# ── Badge taxonomy (the one we add) ──────────────────────────────────────
@dataclass(frozen=True)
class Badge:
    level: str          # "authoritative" | "estimated" | "experimental"
    owner: str | None   # UC principal that vouches for it
    last_certified: str | None

    def markdown(self) -> str:
        icon = {"authoritative": "🟢", "estimated": "🟡", "experimental": "🔴"}.get(
            self.level, "⚪"
        )
        owner_line = f" · owner `@{self.owner}`" if self.owner else ""
        return f"{icon} `{self.level}`{owner_line}"


# ── Parse COMMENT metadata from a Metric View ────────────────────────────
def extract_badge_from_comment(comment: str | None) -> Badge:
    """
    Convention: authors tag Metric View COMMENTs with
        [cert=authoritative|owner=@finance]
    inside the description. Anything missing falls through to 'estimated'.
    """
    comment = (comment or "").lower()
    level = "estimated"
    owner: str | None = None
    for tag in ("authoritative", "experimental", "estimated"):
        if f"cert={tag}" in comment:
            level = tag
            break
    if "owner=@" in comment:
        owner = comment.split("owner=@", 1)[1].split("]", 1)[0]
    return Badge(level=level, owner=owner, last_certified=None)


# ── Access-control hook ──────────────────────────────────────────────────
def allow_for_use_case(badge: Badge, use_case: str) -> tuple[bool, str | None]:
    """
    Strict-mode rule: 'production-reporting' callers may not use
    'experimental' metrics. Returns (allowed, warning).
    """
    if use_case == "production-reporting" and badge.level == "experimental":
        return False, (
            f"Metric is marked experimental. Denied for use_case='production-reporting'. "
            f"Use a metric with cert=authoritative or switch to use_case='exploratory'."
        )
    warning = None
    if badge.level != "authoritative":
        warning = (
            f"Metric certification is {badge.level!r}. "
            f"Lower confidence — cite the badge when reporting."
        )
    return True, warning
