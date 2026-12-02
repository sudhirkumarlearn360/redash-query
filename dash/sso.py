"""Google Workspace sign-in (OpenID Connect). The only way in: there are no passwords.

Flow: /login/google/ -> Google -> /login/google/callback/. Authlib checks the state (one per
attempt), PKCE, and the ID token: signature, issuer, audience, expiry and nonce. Then
match_user() applies our rules: verified email, an allowed company domain (email AND Workspace
`hd`), and a person an admin has already added. Their stable Google ID (`sub`) is linked on the
first sign-in, so a recycled email address can't take over someone else's account.

Emergency access without Google: `manage.py sso_login_link <email>` (one-time, short-lived).
"""
import hashlib
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme

from . import audit
from .models import LoginEvent, LoginLink, SSOIdentity

BACKEND = "dash.sso.SSOBackend"
GOOGLE_METADATA = "https://accounts.google.com/.well-known/openid-configuration"
GOOGLE_ISSUERS = ["https://accounts.google.com", "accounts.google.com"]   # Google uses both forms


# ---------------------------------------------------------------- Google client
_client = {"key": None, "app": None}


def configured():
    return bool(settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET)


def google():
    """The Authlib client, rebuilt if the settings change (tests use override_settings)."""
    from authlib.integrations.django_client import OAuth
    key = (settings.GOOGLE_CLIENT_ID, settings.GOOGLE_CLIENT_SECRET)
    if _client["key"] != key:
        oauth = OAuth()
        oauth.register("google", server_metadata_url=GOOGLE_METADATA,
                       client_id=key[0], client_secret=key[1],
                       client_kwargs={"scope": "openid email profile", "code_challenge_method": "S256",
                                      "default_timeout": 10})
        _client.update(key=key, app=oauth.google)
    return _client["app"]


def claims_options():
    """Checked on every ID token on top of signature / expiry / nonce."""
    return {"iss": {"essential": True, "values": GOOGLE_ISSUERS},
            "aud": {"essential": True, "value": settings.GOOGLE_CLIENT_ID}}


def hd_param():
    """Hint for Google's account picker. One domain: that domain. Several: '*' = Workspace accounts only."""
    domains = settings.SSO_ALLOWED_DOMAINS
    return domains[0] if len(domains) == 1 else "*"


def redirect_uri():
    from django.urls import reverse
    return settings.SITE_URL + reverse("sso_callback")


def site_host():
    return urlsplit(settings.SITE_URL).netloc if settings.SITE_URL else ""


def wrong_host(request):
    """The session cookie is per host: start and finish sign-in on SITE_URL's host."""
    host = site_host()
    return bool(host) and request.get_host().lower() != host.lower()


def clean_next(request, value):
    """Only same-site paths; never back into the sign-in pages."""
    host = {request.get_host()}
    if value and url_has_allowed_host_and_scheme(value, allowed_hosts=host, require_https=request.is_secure()):
        parts = urlsplit(value)
        result = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        # The path alone must still be a plain local path: "//evil.com" or "/\\evil.com" would
        # leave the site even though the full URL looked local.
        if (result.startswith("/") and not result.startswith(("//", "/\\")) and "\\" not in result
                and not result.startswith(("/login", "/logout"))
                and url_has_allowed_host_and_scheme(result, allowed_hosts=host)):
            return result
    return "/"


# ---------------------------------------------------------------- who may sign in
MESSAGES = {
    "unverified": "Google says this email address isn't verified, so it can't be used to sign in.",
    "wrong_domain": "{email} isn't a company Google account. Sign in with your work account ({domains}).",
    "not_added": "{email} hasn't been added to Simple Dash yet. Ask an admin to add you.",
    "conflict": "More than one Simple Dash account uses {email}. Ask an admin to fix it.",
    "relinked": "The Simple Dash account for {email} is linked to a different Google account. "
                "Ask an admin to check it.",
    "inactive": "Your Simple Dash access has been turned off. Ask an admin if this is a mistake.",
    "cancelled": "Sign-in was cancelled.",
    "expired": "Sign-in took too long or was started in another tab. Please try again.",
    "network": "Couldn't reach Google. Please try again in a moment.",
    "google_error": "Google couldn't complete the sign-in. Please try again.",
    "bad_token": "Google's answer couldn't be verified. Please try again.",
    "not_configured": "Google sign-in isn't set up yet.",
}


class Refused(Exception):
    def __init__(self, reason, email="", hd=""):
        super().__init__(reason)
        self.reason, self.email, self.hd = reason, email, hd

    @property
    def message(self):
        msg = MESSAGES[self.reason].format(email=self.email or "This account",
                                           domains=", ".join("@" + d for d in settings.SSO_ALLOWED_DOMAINS))
        if self.reason == "wrong_domain" and self.email:
            msg += f" (Google reported the organisation as: {self.hd or 'none, a personal account'})"
        return msg


def domain_of(email):
    return email.rsplit("@", 1)[1].lower() if "@" in (email or "") else ""


def domain_allowed(domain):
    return bool(domain) and domain.lower() in settings.SSO_ALLOWED_DOMAINS


def match_user(claims):
    """Verified Google claims -> the Simple Dash user, or raise Refused."""
    User = get_user_model()
    email = (claims.get("email") or "").strip()
    sub = str(claims.get("sub") or "")
    hd = (claims.get("hd") or "").strip().lower()
    if not sub or not email or claims.get("email_verified") not in (True, "true"):
        raise Refused("unverified", email, hd)
    # Both must be company domains. They may differ: Google reports the organisation's primary
    # domain as `hd` for addresses on its secondary domains.
    if not domain_allowed(domain_of(email)) or not domain_allowed(hd):
        raise Refused("wrong_domain", email, hd)
    with transaction.atomic():
        ident = (SSOIdentity.objects.select_for_update().select_related("user")
                 .filter(provider="google", subject=sub).first())
        if ident:
            user = ident.user
            if ident.email.lower() != email.lower():           # renamed in Google Workspace
                if User.objects.filter(email__iexact=email).exclude(pk=user.pk).exists():
                    raise Refused("conflict", email, hd)
                ident.email = user.email = email
        else:
            users = list(User.objects.filter(email__iexact=email)[:2])
            if not users:
                raise Refused("not_added", email, hd)
            if len(users) > 1:
                raise Refused("conflict", email, hd)
            user = users[0]
            if SSOIdentity.objects.filter(user=user).exists():
                raise Refused("relinked", email, hd)           # e.g. an address given to a new person
            ident = SSOIdentity(user=user, provider="google", subject=sub, email=email)
        if not user.is_active:
            raise Refused("inactive", email, hd)
        ident.hd, ident.last_seen = hd, timezone.now()
        ident.save()
        if claims.get("given_name") or claims.get("family_name"):
            user.first_name = (claims.get("given_name") or "")[:150]
            user.last_name = (claims.get("family_name") or "")[:150]
        user.save(update_fields=["email", "first_name", "last_name"])
    return user


def validate_email_for(email, user=None):
    """Admin form / command check: a company address no other account uses. -> normalised email."""
    email = (email or "").strip()
    if not email:
        raise ValidationError("Enter the person's Google Workspace email address.")
    if settings.SSO_ALLOWED_DOMAINS and not domain_allowed(domain_of(email)):
        raise ValidationError("Only these domains can sign in: "
                              + ", ".join("@" + d for d in settings.SSO_ALLOWED_DOMAINS))
    others = get_user_model().objects.filter(email__iexact=email)
    if user is not None and user.pk:
        others = others.exclude(pk=user.pk)
    if others.exists():
        raise ValidationError("Another account already uses this email address.")
    return email


def sign_out_everywhere(user):
    """Ends all of the user's sessions: Django ties each session to the (unusable) password hash."""
    user.set_unusable_password()
    user.save(update_fields=["password"])
    audit.log("user.signout_all", user)


# ---------------------------------------------------------------- backend
class SSOBackend(ModelBackend):
    """Permissions and groups work as usual (ModelBackend); passwords are never accepted.
    Users are signed in only by the SSO / login-link views, after their own checks."""

    def authenticate(self, request, username=None, password=None, sso_user=None, **kwargs):
        if sso_user is not None and self.user_can_authenticate(sso_user):
            return sso_user
        return None

    # get_user() (inherited) returns active users only, so turning a user off signs them out.


# ---------------------------------------------------------------- one-time links
def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def create_link(user, minutes=None, created_by=""):
    token = secrets.token_urlsafe(32)
    minutes = minutes or settings.LOGIN_LINK_MINUTES
    LoginLink.objects.create(user=user, token_hash=_hash(token), created_by=created_by[:150],
                             expires_at=timezone.now() + timedelta(minutes=minutes))
    return token


def peek_link(token):
    """The valid, unused link for this token (doesn't use it up), or None."""
    return (LoginLink.objects.select_related("user")
            .filter(token_hash=_hash(token or ""), used_at__isnull=True, expires_at__gt=timezone.now(),
                    user__is_active=True).first())


def use_link(token, ip=None):
    """Use the link up (once, atomically). -> its active user, or None."""
    h = _hash(token or "")
    now = timezone.now()
    if LoginLink.objects.filter(token_hash=h, used_at__isnull=True, expires_at__gt=now).update(
            used_at=now, used_ip=ip) != 1:
        return None
    user = LoginLink.objects.select_related("user").get(token_hash=h).user
    return user if user.is_active else None


# ---------------------------------------------------------------- audit
def client_ip(request):
    if settings.BEHIND_TLS_PROXY:
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[-1].strip()
        if forwarded:
            return forwarded
    return request.META.get("REMOTE_ADDR") or None


def record(request, method, ok, reason="", user=None, email="", hd=""):
    try:
        LoginEvent.objects.create(
            user=user if user is not None and user.pk else None,
            email=(email or (user.email if user is not None else ""))[:254], hd=hd[:255], method=method,
            ok=ok, reason=reason[:40], ip=client_ip(request) if request is not None else None,
            user_agent=(request.META.get("HTTP_USER_AGENT", "") if request is not None else "")[:300])
    except ValueError:   # malformed IP from a proxy header: still keep the event
        LoginEvent.objects.create(user=user if user is not None and user.pk else None, email=email[:254],
                                  hd=hd[:255], method=method, ok=ok, reason=reason[:40])


# ---------------------------------------------------------------- signed out mid-work
class SignedOutMiddleware:
    """Signed-out API calls get 401 JSON (the page shows 'Sign in again'), not an HTML redirect.
    A signed-out page form (POST) sends people back to the page they were on, not the POST URL."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not request.user.is_authenticated:
            path = request.path
            if path.startswith("/api/"):
                return JsonResponse({"error": "You've been signed out. Sign in again, then retry.",
                                     "code": "signed_out", "login": "/login/?next=/signed-in/"}, status=401)
            if request.method == "POST" and not path.startswith(("/login/", "/logout/", "/admin/")):
                return redirect_to_login(clean_next(request, request.headers.get("Referer", "")))
        return self.get_response(request)
