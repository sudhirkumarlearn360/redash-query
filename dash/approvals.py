"""Approval workflow: saving is free; HEAVY queries need an approver's OK before they run.

Rules
- Heavy = the health check rates it Slow or Will choke (APPROVAL_LEVEL), or can't estimate it.
- Light queries run for everyone who can see them. Nobody needs to approve them.
- A heavy query runs once an approved saved query has exactly the same SQL+database
  (fingerprint). Editing the SQL cancels the approval.
- Approvers may run a heavy query themselves after a confirm click (logged as an override),
  but only from the editor; dashboards never run unapproved heavy queries.
- Only the owner requests approval (from draft or rejected), and only for a heavy query.
- Only users with dash.approve_query decide, and never on their own query.
"""
from django.db import transaction
from django.utils import timezone

from . import analyzer
from .models import LEVELS, UNESTIMATED, Query, QueryReview, fingerprint, is_heavy

OK, NEEDS_CONFIRM, NEEDS_APPROVAL, OVERRIDE = "ok", "needs_confirm", "needs_approval", "override"
UNAVAILABLE = "unavailable"        # couldn't reach the database to check: nothing runs, try again


class ApprovalError(Exception):
    pass


def can_approve(user, query):
    return user.has_perm("dash.approve_query") and query.owner_id != user.id


def can_run_saved(user, query):
    """Every signed-in user may see and open saved queries. Whether it actually runs is
    decided by gate() (heavy queries need approval)."""
    return bool(user and user.is_authenticated)


def approved_sql(database, sql):
    """The approved saved query with exactly this SQL+database, if any."""
    return Query.objects.filter(status=Query.APPROVED, archived_at__isnull=True,
                                approved_hash=fingerprint(database or None, sql)).first()


def _covers(approved, level):
    """An approval covers values up to as heavy as what the approver saw (not, e.g., 'all years'
    in place of 'last 7 days')."""
    rank = LEVELS + [UNESTIMATED]
    if level not in rank or approved.approved_level not in rank:
        return False                                  # unknown either way: not covered (fail closed)
    return rank.index(level) <= rank.index(approved.approved_level)


def record_health(query, health):
    """Remember the latest health level on the saved query (without touching 'updated').
    Not for a database hiccup ('transient'): that says nothing about the query."""
    level = health.get("level") if isinstance(health, dict) else health
    if isinstance(health, dict) and health.get("transient"):
        return
    if level and level != "unknown" and level != query.health_level:
        Query.objects.filter(pk=query.pk).update(health_level=level, health_checked_at=timezone.now())
        query.health_level = level


def gate(user, sql, database, confirm=False, allow_override=True, limit=False, guard=True, bound=None):
    """-> (verdict, health). verdict: ok | needs_confirm | needs_approval | override | unavailable.
    database is a location; bound = params.bind() result (the plan uses those values; approval covers
    the SQL as written). limit=True (the 'Limit N' tick box) is checked as the limited query MySQL runs."""
    health = analyzer.analyze(sql, database or None, limit=limit, guard=guard, bound=bound)   # guard=False: downloads
    if health.get("transient"):
        return UNAVAILABLE, health
    if not is_heavy(health["level"]):
        return OK, health
    approved = approved_sql(database, sql)
    if approved and _covers(approved, health["level"]):
        return OK, health
    if allow_override and user.has_perm("dash.approve_query"):
        return (OVERRIDE if confirm else NEEDS_CONFIRM), health
    return NEEDS_APPROVAL, health


def _log(query, action, actor, note=""):
    QueryReview.objects.create(query=query, action=action, actor=actor, note=note, sql_hash=query.fingerprint)


@transaction.atomic
def request_approval(query, user):
    if query.owner_id != user.id:
        raise ApprovalError("Only the owner can request approval.")
    if query.status not in (Query.DRAFT, Query.REJECTED):
        raise ApprovalError(f"This query is already {query.get_status_display().lower()}.")
    from . import params
    bound = params.bind_defaults(query)
    health = analyzer.analyze(query.sql, query.location or None, bound=bound)
    if health.get("transient"):
        raise ApprovalError("Couldn't reach the database to check this query. Try again in a moment.")
    if bound is not None or not params.found(query.sql):
        record_health(query, health)
    if bound is None and params.found(query.sql):
        raise ApprovalError("Give every parameter a default value first, so the approver can see how heavy "
                            "the query really is.")
    if not is_heavy(health["level"]):
        raise ApprovalError(f"No approval needed: this query is {health['label']}, so anyone can run it.")
    query.status, query.review_note = Query.PENDING, ""
    query.save(update_fields=["status", "review_note"])
    _log(query, "requested", user)


@transaction.atomic
def decide(query, reviewer, action, note="", seen_hash=""):
    """action: approve | reject | revoke.
    seen_hash is the fingerprint of the SQL the reviewer was shown; if the query changed
    since (edited and re-requested), the decision is refused instead of applying to unseen SQL."""
    query = Query.objects.select_for_update().get(pk=query.pk)   # serialise concurrent decisions
    if not seen_hash or seen_hash != query.fingerprint:
        raise ApprovalError("This query changed after you opened it. Reload and review the current SQL.")
    last_request = query.reviews.filter(action="requested").first()
    if last_request and last_request.actor_id == reviewer.id:
        raise ApprovalError("You submitted this query, so someone else has to review it.")
    # On ANY query: approval covers this SQL everywhere (approved_sql), so the author of a copy can't approve it.
    if QueryReview.objects.filter(sql_hash=query.fingerprint, actor=reviewer, action="edited").exists():
        raise ApprovalError("You wrote or changed this SQL, so someone else has to review it.")
    if action == "approve":
        if not last_request or last_request.sql_hash != query.fingerprint:
            raise ApprovalError("The SQL differs from what was submitted for approval. Ask the owner to re-request.")
    if not can_approve(reviewer, query):
        raise ApprovalError("You can't review this query (you need approver rights, and it can't be your own).")
    note = (note or "").strip()
    if action == "approve":
        if query.status != Query.PENDING:
            raise ApprovalError("Only pending queries can be approved.")
        # The level the approver approves: checked now, with the default parameter values.
        from . import params
        health = analyzer.analyze(query.sql, query.location or None, bound=params.bind_defaults(query))
        if health.get("transient") or health.get("level") not in LEVELS + [UNESTIMATED]:
            raise ApprovalError("Couldn't estimate this query right now, so it can't be approved yet. Try again.")
        query.status, query.approved_hash = Query.APPROVED, query.fingerprint
        query.approved_level = health["level"]
        query.approved_by, query.approved_at = reviewer, timezone.now()
        _log(query, "approved", reviewer, note)
    elif action == "reject":
        if query.status != Query.PENDING:
            raise ApprovalError("Only pending queries can be rejected.")
        if not note:
            raise ApprovalError("Please say why it was rejected.")
        query.status = Query.REJECTED
        _log(query, "rejected", reviewer, note)
    elif action == "revoke":
        if query.status != Query.APPROVED:
            raise ApprovalError("Only approved queries can be revoked.")
        if not note:
            raise ApprovalError("Please say why it was revoked.")
        query.status, query.approved_hash, query.approved_level = Query.DRAFT, "", ""
        _log(query, "revoked", reviewer, note)
    else:
        raise ApprovalError("Unknown action.")
    query.review_note = note
    query.save()


def on_created(query, user):
    """Record who wrote the first version, so they can never approve it."""
    _log(query, "edited", user, "created")


def on_saved(query, old_fingerprint, user):
    """After an edit: record the author of the new SQL; the old approval no longer applies."""
    if old_fingerprint and old_fingerprint != query.fingerprint:
        _log(query, "edited", user)
    if old_fingerprint and old_fingerprint != query.fingerprint and query.status != Query.DRAFT:
        query.status, query.approved_hash, query.review_note = Query.DRAFT, "", ""
        query.save(update_fields=["status", "approved_hash", "review_note"])
        _log(query, "reset", user, "SQL or database changed; approval needed again.")
