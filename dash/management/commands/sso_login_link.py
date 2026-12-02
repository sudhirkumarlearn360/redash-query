"""Emergency access when Google sign-in is down or not set up: a one-time sign-in link."""
import getpass

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.urls import reverse

from dash import sso
from dash.models import LoginEvent


class Command(BaseCommand):
    help = "Print a one-time sign-in link for a person (works once, expires after LOGIN_LINK_MINUTES)."

    def add_arguments(self, parser):
        parser.add_argument("who", help="email (or username of an old account)")
        parser.add_argument("--minutes", type=int, default=None)

    def handle(self, *args, who, minutes, **opts):
        if minutes is not None and not 1 <= minutes <= 60:
            raise CommandError("--minutes must be between 1 and 60")
        User = get_user_model()
        users = list(User.objects.filter(email__iexact=who)[:2]) or list(User.objects.filter(username=who))
        if len(users) != 1:
            raise CommandError(f"No single account matches {who!r}")
        user = users[0]
        if not user.is_active:
            raise CommandError(f"{who} is deactivated; turn their access on in the admin first")
        try:
            created_by = getpass.getuser()
        except Exception:
            created_by = "unknown"
        token = sso.create_link(user, minutes, created_by)
        sso.record(None, LoginEvent.LINK_ISSUED, True, f"by:{created_by}"[:40], user=user)
        base = settings.SITE_URL or "http://127.0.0.1:8000"
        self.stdout.write(base + reverse("sso_link", args=[token]))
        self.stderr.write(f"One-time link for {user.email or user.username}; it expires in "
                          f"{minutes or settings.LOGIN_LINK_MINUTES} minutes. Don't share it.")
