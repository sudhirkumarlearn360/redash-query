"""Sign-in / sign-out pages. Google is the only way in; see dash/sso.py for the rules."""
import logging

from django.conf import settings
from django.contrib import auth
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponseRedirect
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import audit, sso
from .models import LoginEvent

log = logging.getLogger(__name__)


def _fail(request, reason, message=None, email="", hd=""):
    sso.record(request, LoginEvent.GOOGLE, False, reason, email=email, hd=hd)
    request.session["sso_error"] = message or sso.MESSAGES[reason]
    return redirect("login")


@require_GET
def login_page(request):
    if sso.wrong_host(request):
        return HttpResponseRedirect(settings.SITE_URL + request.get_full_path())
    nxt = sso.clean_next(request, request.GET.get("next"))
    if request.user.is_authenticated:
        return redirect(nxt)
    return render(request, "registration/login.html", {
        "next": nxt, "error": request.session.pop("sso_error", ""),
        "signed_out": request.GET.get("signed_out") == "1", "configured": sso.configured(),
        "domains": settings.SSO_ALLOWED_DOMAINS})


@require_GET
def google_start(request):
    if sso.wrong_host(request):
        return HttpResponseRedirect(settings.SITE_URL + request.get_full_path())
    if not sso.configured():
        request.session["sso_error"] = sso.MESSAGES["not_configured"]
        return redirect("login")
    request.session["sso_next"] = sso.clean_next(request, request.GET.get("next"))
    try:
        return sso.google().authorize_redirect(request, sso.redirect_uri(), prompt="select_account",
                                               hd=sso.hd_param())
    except Exception as e:                       # Google's discovery document unreachable, etc.
        log.warning("Google sign-in start failed: %s", e)
        return _fail(request, "network")


@require_GET
def google_callback(request):
    from authlib.integrations.base_client.errors import MismatchingStateError, OAuthError
    from joserfc.errors import JoseError
    from requests import RequestException

    if not sso.configured():
        return _fail(request, "not_configured")
    error = request.GET.get("error")
    if error:
        return _fail(request, "cancelled" if error == "access_denied" else "google_error")
    try:
        token = sso.google().authorize_access_token(request, claims_options=sso.claims_options())
    except MismatchingStateError:
        return _fail(request, "expired")
    except OAuthError as e:
        log.warning("Google sign-in error: %s", e)
        return _fail(request, "google_error")
    except JoseError as e:                       # bad signature / issuer / audience / expiry / nonce
        log.warning("Google ID token rejected: %s", e)
        return _fail(request, "bad_token")
    except RequestException as e:
        log.warning("Google unreachable: %s", e)
        return _fail(request, "network")
    except Exception:                            # anything unexpected: never a 500 mid sign-in
        log.exception("Google sign-in failed")
        return _fail(request, "google_error")
    claims = token.get("userinfo")
    if not claims:
        return _fail(request, "bad_token")
    try:
        with audit.acting(label=f"{claims.get('email', '')} (Google sign-in)", source="web"):
            user = sso.match_user(claims)       # first sign-in links the Google account: logged
    except sso.Refused as r:
        return _fail(request, r.reason, r.message, email=r.email, hd=r.hd)
    nxt = request.session.pop("sso_next", "/")
    auth.login(request, user, backend=sso.BACKEND)          # new session key and CSRF token
    sso.record(request, LoginEvent.GOOGLE, True, user=user, email=claims.get("email", ""),
               hd=claims.get("hd", ""))
    return redirect(nxt)


@require_http_methods(["GET", "POST"])
def link_login(request, token):
    """Emergency one-time link. GET only shows a button, so link previews can't use it up."""
    if request.method == "GET":
        link = sso.peek_link(token)
        return render(request, "dash/login_link.html", {"link": link}, status=200 if link else 410)
    user = sso.use_link(token, sso.client_ip(request))
    if not user:
        sso.record(request, LoginEvent.LINK, False, "invalid_link")
        return render(request, "dash/login_link.html", {"link": None}, status=410)
    auth.login(request, user, backend=sso.BACKEND)
    sso.record(request, LoginEvent.LINK, True, user=user)
    return redirect("dashboards")


@require_POST
def logout_view(request):
    if request.user.is_authenticated:
        sso.record(request, LoginEvent.LOGOUT, True, user=request.user)
    auth.logout(request)
    return HttpResponseRedirect("/login/?signed_out=1")


@login_required
def signed_in(request):
    return render(request, "dash/signed_in.html")


def admin_login(request):
    """The admin has no password form: send people to Google sign-in."""
    nxt = request.GET.get("next") or "/admin/"
    from django.contrib.auth.views import redirect_to_login
    return redirect_to_login(sso.clean_next(request, nxt))


def not_found(request, *args, **kwargs):
    raise Http404("Passwords aren't used: sign-in is with Google only.")


def csrf_failure(request, reason=""):
    return render(request, "dash/csrf_failure.html", status=403)
