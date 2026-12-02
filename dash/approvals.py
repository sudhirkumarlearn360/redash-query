"""Approval workflow: maker-checker on saved queries.

Rules
- Only the owner requests approval (from draft or rejected).
- Only users with dash.approve_query decide, and never on their own query.
- Approval is tied to the SQL+database fingerprint: any edit resets the query to draft.
"""
from django.db import transaction
from django.utils import timezone

from .models import Query, QueryReview


class ApprovalError(Exception):
    pass


def can_approve(user, query):
    return user.has_perm("dash.approve_query") and query.owner_id != user.id


def can_run_saved(user, query):
    """Approved queries run for everyone; drafts only for their owner and approvers."""
    if query.is_approved:
        return True
    return query.owner_id == user.id or user.has_perm("dash.approve_query")


def _log(query, action, actor, note=""):
    QueryReview.objects.create(query=query, action=action, actor=actor, note=note, sql_hash=query.fingerprint)


@transaction.atomic
def request_approval(query, user):
    if query.owner_id != user.id:
        raise ApprovalError("Only the owner can request approval.")
    if query.status not in (Query.DRAFT, Query.REJECTED):
        raise ApprovalError(f"This query is already {query.get_status_display().lower()}.")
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
    if query.reviews.filter(sql_hash=query.fingerprint, actor=reviewer, action="edited").exists():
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
        query.status, query.approved_hash = Query.APPROVED, query.fingerprint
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
        query.status, query.approved_hash = Query.DRAFT, ""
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
