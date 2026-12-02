"""Set the one Owner: first setup, or recovery when the Owner has left. Needs server access."""
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from dash import audit, roles, sso

from .sso_add_user import os_user


class Command(BaseCommand):
    help = ("Make this person the Owner (there is exactly one). The previous Owner becomes an Admin. "
            "Example: sso_set_owner you@careers360.com --existing admin")

    def add_arguments(self, parser):
        parser.add_argument("email")
        parser.add_argument("--existing", metavar="USERNAME",
                            help="put the email on this existing account (keeps its queries and history)")

    def handle(self, *args, email, existing, **opts):
        User = get_user_model()
        with audit.acting(label=f"system:{os_user()}", source="command"):
            if existing:
                user = User.objects.filter(username=existing).first()
                if not user:
                    raise CommandError(f"No account with username {existing!r}")
            else:
                user = User.objects.filter(email__iexact=email.strip()).first()
            try:
                email = sso.validate_email_for(email, user)
            except ValidationError as e:
                raise CommandError(f"{email}: {' '.join(e.messages)}")
            if user is None:
                user = User(username=email.lower())
            elif user.email.lower() != email.lower():
                sso.SSOIdentity.objects.filter(user=user).delete()
            user.email, user.is_active = email, True
            user.set_unusable_password()
            user.save()
            if user.is_superuser:
                self.stdout.write(self.style.SUCCESS(f"{email} is already the Owner."))
                return
            try:
                roles.transfer_ownership(user, allow_any_role=True)
            except roles.RoleError as e:
                raise CommandError(str(e))
        self.stdout.write(self.style.SUCCESS(f"{email} is now the Owner and can sign in with Google."))
