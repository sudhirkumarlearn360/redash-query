"""Add people who may sign in with Google (or put an email on an existing account)."""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from dash import sso

ROLES = {"viewer": "Viewers", "analyst": "Analysts", "approver": "Approvers"}


class Command(BaseCommand):
    help = "Add people who may sign in with Google, e.g. sso_add_user a@careers360.com --role Analyst"

    def add_arguments(self, parser):
        parser.add_argument("emails", nargs="+")
        parser.add_argument("--role", required=True, help="Viewer, Analyst or Approver")
        parser.add_argument("--staff", action="store_true", help="can open the admin panel")
        parser.add_argument("--superuser", action="store_true", help="full admin rights (implies --staff)")
        parser.add_argument("--existing", metavar="USERNAME",
                            help="put the email on this existing account (keeps its queries and history)")

    def handle(self, *args, emails, role, staff, superuser, existing, **opts):
        group_name = ROLES.get(role.strip().lower().rstrip("s"))
        if not group_name:
            raise CommandError("--role must be Viewer, Analyst or Approver")
        group = Group.objects.get(name=group_name)
        if existing and len(emails) != 1:
            raise CommandError("--existing takes exactly one email")
        User = get_user_model()
        for email in emails:
            user = None
            if existing:
                user = User.objects.filter(username=existing).first()
                if not user:
                    raise CommandError(f"No account with username {existing!r}")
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
            user.is_staff = user.is_staff or staff or superuser
            user.is_superuser = user.is_superuser or superuser
            user.set_unusable_password()
            user.save()
            user.groups.add(group)
            self.stdout.write(self.style.SUCCESS(f"{email}: {group_name}"
                                                 + (", superuser" if user.is_superuser else ", staff" if user.is_staff else "")
                                                 + (f" (account {user.username})" if existing else "")
                                                 + ". They can now sign in with Google."))
