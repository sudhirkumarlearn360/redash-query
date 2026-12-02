"""Who is who, and who may manage whom. One role per person.

    Owner     exactly one account (is_superuser). Everything, including managing Admins and
              handing ownership to an Admin.
    Admin     group "Admins" (is_staff). Everything in the app; in the admin panel adds and manages
              Approvers, Analysts and Viewers (not Admins, not the Owner).
    Approver / Analyst / Viewer   as before (groups), no admin panel.

The admin panel, the server commands and the tests all go through these functions.
"""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import transaction

from . import audit

OWNER, ADMIN, APPROVER, ANALYST, VIEWER = "owner", "admin", "approver", "analyst", "viewer"
ORDER = [OWNER, ADMIN, APPROVER, ANALYST, VIEWER]
GROUPS = {ADMIN: "Admins", APPROVER: "Approvers", ANALYST: "Analysts", VIEWER: "Viewers"}
LABELS = {OWNER: "Owner", ADMIN: "Admin", APPROVER: "Approver", ANALYST: "Analyst", VIEWER: "Viewer"}
DESCRIPTIONS = {
    OWNER: "One account. Everything, including adding and removing Admins and handing over ownership.",
    ADMIN: "Everything in the app (run, approve, download, edit any query or dashboard). "
           "Adds and manages Approvers, Analysts and Viewers.",
    APPROVER: "Analyst + approves other people's heavy queries.",
    ANALYST: "Writes and runs SQL, saves queries, builds dashboards, downloads.",
    VIEWER: "Opens dashboards and saved queries (read-only).",
}
GROUP_ROLE = {v: k for k, v in GROUPS.items()}


class RoleError(Exception):
    pass


def role_of(user):
    """'owner' / 'admin' / 'approver' / 'analyst' / 'viewer', or None (no role yet)."""
    if user is None or not getattr(user, "pk", None):
        return None
    if user.is_superuser:
        return OWNER
    names = {g.name for g in user.groups.all()}
    for role in (ADMIN, APPROVER, ANALYST, VIEWER):
        if GROUPS[role] in names:
            return role
    return None


def label(role):
    return LABELS.get(role, "No role")


def assignable_roles(actor):
    """Roles this person may give to others."""
    r = role_of(actor)
    if r == OWNER:
        return [ADMIN, APPROVER, ANALYST, VIEWER]
    if r == ADMIN:
        return [APPROVER, ANALYST, VIEWER]
    return []


def can_manage(actor, target):
    """May `actor` change `target`'s role or access (activate, deactivate, sign out)? Never yourself."""
    if actor is None or target is None or not actor.is_active or actor.pk == target.pk:
        return False
    a, t = role_of(actor), role_of(target)
    if a == OWNER:
        return t != OWNER
    if a == ADMIN:
        return t in (None, APPROVER, ANALYST, VIEWER)
    return False


def current_owner():
    return get_user_model().objects.filter(is_superuser=True).first()


def set_role(user, role, actor=None):
    """Give `user` exactly one role (not Owner). Checks `actor` when given. Logged once."""
    if role not in GROUPS:
        raise RoleError("Choose Admin, Approver, Analyst or Viewer.")
    if actor is not None:
        if role not in assignable_roles(actor):
            raise RoleError(f"You can't give the {label(role)} role.")
        if user.pk and not can_manage(actor, user):
            raise RoleError("You can't change this person's role.")
    old = role_of(user)
    if old == OWNER:
        raise RoleError("The Owner's role changes only by transferring ownership.")
    with transaction.atomic(), audit.quiet():
        user.groups.remove(*Group.objects.filter(name__in=GROUPS.values()))
        user.groups.add(Group.objects.get(name=GROUPS[role]))
        if user.is_staff != (role == ADMIN):
            user.is_staff = role == ADMIN
            user.save(update_fields=["is_staff"])
    if old != role:
        audit.log("user.role", user, changes={"role": [label(old) if old else None, label(role)]})


def transfer_ownership(new_owner, actor=None, allow_any_role=False):
    """Make `new_owner` the one Owner; the previous Owner becomes an Admin.
    From the admin panel only the Owner can do this, and only to an active Admin.
    The server command (allow_any_role) can also bootstrap or recover ownership."""
    User = get_user_model()
    with transaction.atomic():
        locked = {u.pk: u for u in User.objects.select_for_update().filter(is_superuser=True)}
        new_owner = User.objects.select_for_update().get(pk=new_owner.pk)
        old_owner = next(iter(locked.values()), None)
        if actor is not None and (old_owner is None or actor.pk != old_owner.pk):
            raise RoleError("Only the Owner can hand over ownership.")
        if not new_owner.is_active:
            raise RoleError("The new Owner must be active.")
        if old_owner is not None and old_owner.pk == new_owner.pk:
            raise RoleError(f"{audit.person_label(new_owner)} is already the Owner.")
        if not allow_any_role and role_of(new_owner) != ADMIN:
            raise RoleError("Make the person an Admin first; ownership can only go to an Admin.")
        admins = Group.objects.get(name=GROUPS[ADMIN])
        with audit.quiet():
            for old in locked.values():                # normally exactly one
                old.is_superuser, old.is_staff = False, True
                old.save(update_fields=["is_superuser", "is_staff"])
                old.groups.remove(*Group.objects.filter(name__in=GROUPS.values()))
                old.groups.add(admins)
            new_owner.is_superuser = new_owner.is_staff = True
            new_owner.save(update_fields=["is_superuser", "is_staff"])
            new_owner.groups.remove(*Group.objects.filter(name__in=GROUPS.values()))
            new_owner.groups.add(admins)
        audit.log("owner.transfer", new_owner,
                  changes={"owner": [audit.person_label(old_owner) or None, audit.person_label(new_owner)]})
    return new_owner
