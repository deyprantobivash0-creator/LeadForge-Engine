"""Pure signed-off sandbox business guards, not database authority or settlement.

Callers must obtain live membership and persisted evidence server-side. These
values are never accepted as authorization from a request body.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

ORGANIZATION_DAILY_CAP = 20
SENDER_DAILY_CAP = 20
APPROVAL_LIFETIME = timedelta(hours=24)
AUTHORIZATION_LIFETIME = timedelta(seconds=60)
ELIGIBLE_RECOMMENDATIONS = frozenset({"QUALIFY", "PREPARE_OUTREACH", "NURTURE"})


def utc_day(when: datetime) -> str:
    if type(when) is not datetime or when.tzinfo is None or when.utcoffset() is None:
        raise ValueError("Aware timestamp required.")
    return when.astimezone(timezone.utc).date().isoformat()


def require_aware(when: datetime) -> datetime:
    utc_day(when)
    return when.astimezone(timezone.utc)


def review_allowed(*, role: str, active: bool, actor_id: int, prepared_by: int) -> bool:
    return (active is True and role in {"owner", "admin"}
            and type(actor_id) is int and actor_id > 0
            and type(prepared_by) is int and prepared_by > 0 and actor_id != prepared_by)


def approval_current(approved_at: datetime, now: datetime) -> bool:
    approved_at, now = require_aware(approved_at), require_aware(now)
    return timedelta(0) <= now - approved_at < APPROVAL_LIFETIME


@dataclass(frozen=True)
class EligibilityFacts:
    """Server-side evaluation inputs. No input in this class grants live rights."""
    same_tenant: bool
    recipient_matches: bool
    synthetic: bool
    provenance_present: bool
    consent_fixture_present: bool
    jurisdiction_fixture_present: bool
    sender_ready: bool
    suppressed: bool
    safety_store_available: bool
    disabled: bool

    def blockers(self) -> tuple[str, ...]:
        # Invalid/unknown facts fail closed, including values that merely look truthy.
        for name in self.__dataclass_fields__:
            if type(getattr(self, name)) is not bool:
                return ("EVIDENCE_INVALID",)
        checks = (
            (not self.same_tenant, "FOREIGN_OR_UNAVAILABLE"),
            (not self.recipient_matches, "RECIPIENT_CHANGED"),
            (not self.synthetic, "LIVE_DISABLED"),
            (not self.provenance_present, "PROVENANCE_MISSING"),
            (not self.consent_fixture_present, "CONSENT_MISSING"),
            (not self.jurisdiction_fixture_present, "JURISDICTION_UNKNOWN"),
            (not self.sender_ready, "SENDER_UNVERIFIED"),
            (not self.safety_store_available, "SAFETY_STORE_UNAVAILABLE"),
            (self.suppressed, "SUPPRESSED"),
            (self.disabled, "DISPATCH_DISABLED"),
        )
        return tuple(code for blocked, code in checks if blocked)

    def result(self) -> str:
        return "BLOCKED" if self.blockers() else "ALLOW_SANDBOX"


def quota_available(organization_used: int, sender_used: int) -> bool:
    """Boundary predicate only. Caller must serialize and persist reservations.

    This function does not implement concurrency, idempotency or accounting.
    Unknown attempts must be included in both supplied durable counts.
    """
    return (type(organization_used) is int and type(sender_used) is int
            and 0 <= organization_used < ORGANIZATION_DAILY_CAP
            and 0 <= sender_used < SENDER_DAILY_CAP)
