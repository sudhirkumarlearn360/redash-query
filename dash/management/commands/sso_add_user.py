"""Add people who may sign in with Google (or put an email on an existing account)."""
import getpass

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from dash import audit, roles, sso

ROLE_NAMES = {"admin": roles.ADMIN, "approver": roles.APPROVER, "analyst": roles.ANALYST, "viewer": roles.VIEWER}


def os_user():
    try:
        return getpass.getuser()
    except Exception:
        return "unknown"


class Command(BaseCommand):
    help = ("Add people who may sign in with Google, e.g. sso_add_user a@careers360.com --role Analyst. "
            "Roles: Admin, Approver, Analyst, Viewer. The Owner is set with sso_set_owner.")

    def add_arguments(self, parser):
        parser.add_argument("emails", nargs="+")
        parser.add_argument("--role", required=True, help="Admin, Approver, Analyst or Viewer")
        parser.add_argument("--existing", metavar="USERNAME",
                            help="put the email on this existing account (keeps its queries and history)")

    def handle(self, *args, emails, role, existing, **opts):
        key = role.strip().lower().rstrip("s")
        if key == "owner":
            raise CommandError("There is one Owner; use: manage.py sso_set_owner <email>")
        role = ROLE_NAMES.get(key)
        if not role:
            raise CommandError("--role must be Admin, Approver, Analyst or Viewer")
        if existing and len(emails) != 1:
            raise CommandError("--existing takes exactly one email")
        User = get_user_model()
        with audit.acting(label=f"system:{os_user()}", source="command"):
            for email in emails:
                user = None
                if existing:
                    user = User.objects.filter(username=existing).first()
                    if not user:
                        raise CommandError(f"No account with username {existing!r}")
                    if user.is_superuser:
                        raise CommandError(f"{existing} is the Owner; the Owner's role can't be changed here")
                try:
                    email = sso.validate_email_for(email, user)
                except ValidationError as e:
                    raise CommandError(f"{email}: {' '.join(e.messages)}")
                if user is None:
                    user = User(username=email.lower())
                elif user.email.lower() != email.lower():
                    sso.SSOIdentity.objects.filter(user=user).delete()   # a different address: link afresh
                user.email = email
                user.is_active = True
                user.set_unusable_password()
                user.save()
                roles.set_role(user, role)
                self.stdout.write(self.style.SUCCESS(
                    f"{email}: {roles.label(role)}" + (f" (account {user.username})" if existing else "")
                    + ". They can now sign in with Google."))
