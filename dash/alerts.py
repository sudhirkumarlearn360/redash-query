"""Alerts: after each scheduled run, compare a value from the first row and notify by email / Slack
when the state changes (OK -> Triggered and back), or every time if the alert says so."""
import logging
import re
from datetime import timedelta

import requests
from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

from .models import Alert, AlertEvent

log = logging.getLogger("dash.alerts")
SLACK_PREFIX = "https://hooks.slack.com/"
EMAIL_RE = re.compile(r"^[^@\s,]+@[^@\s,]+\.[^@\s,]+$")


class AlertSetupError(ValueError):
    pass


# ---------------------------------------------------------------- recipients
def parse_emails(text):
    emails = [e.strip() for e in re.split(r"[,\s;]+", text or "") if e.strip()]
    bad = [e for e in emails if not EMAIL_RE.match(e)]
    if bad:
        raise AlertSetupError(f"Not an email address: {', '.join(bad[:3])}")
    # Company addresses only (the sign-in domains): alerts carry query data and go out from our mail server.
    allowed = settings.SSO_ALLOWED_DOMAINS
    outside = [e for e in emails if allowed and e.rsplit("@", 1)[1].lower() not in allowed]
    if outside:
        raise AlertSetupError(f"Only company addresses (@{', @'.join(allowed)}): {', '.join(outside[:3])}")
    return emails[:50]


def slack_text(message):
    """Slack reads & < > as markup (<!channel>, <url|label>): escape them so names and values are plain text."""
    return message.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def parse_slack(text):
    urls = [u.strip() for u in (text or "").splitlines() if u.strip()]
    bad = [u for u in urls if not u.startswith(SLACK_PREFIX)]
    if bad:   # only Slack's own webhook host: alerts can't be pointed at internal servers
        raise AlertSetupError("Slack URLs must start with https://hooks.slack.com/")
    return urls[:10]


# ---------------------------------------------------------------- evaluating
def _number(v):
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return None


def evaluate(alert, data):
    """-> (state, value text) for a run result {columns, rows}."""
    rows, cols = data.get("rows") or [], data.get("columns") or []
    if alert.op == "no_rows":
        return ("triggered" if not rows else "ok"), str(len(rows))
    if not rows:
        return "unknown", ""
    column = alert.column or (cols[0] if cols else "")
    if column not in cols:
        return "unknown", ""
    raw = rows[0][cols.index(column)]
    value = "" if raw is None else str(raw)
    if alert.op == "changed":
        return ("triggered" if alert.last_value != "" and value != alert.last_value else "ok"), value
    a, b = _number(value), _number(alert.value)
    left, right = (a, b) if a is not None and b is not None else (value, alert.value)
    hit = {"gt": left > right, "gte": left >= right, "lt": left < right, "lte": left <= right,
           "eq": left == right, "ne": left != right}[alert.op]
    return ("triggered" if hit else "ok"), value


def _should_notify(alert, new_state, now):
    if new_state == "triggered":
        if alert.state != "triggered" or alert.notify == "each":
            return True
        return bool(alert.rearm_minutes and alert.last_notified_at
                    and now - alert.last_notified_at >= timedelta(minutes=alert.rearm_minutes))
    return new_state == "ok" and alert.state == "triggered"            # back to normal


def describe(alert, state, value):
    cond = dict(Alert.OPS)[alert.op]
    what = f"“{alert.column or 'first column'}” {cond}" + (f" {alert.value}" if alert.op not in ("changed", "no_rows") else "")
    head = {"triggered": "TRIGGERED", "ok": "back to normal", "unknown": "can't be checked"}[state]
    link = f"{settings.SITE_URL}/query/{alert.query_id}/" if settings.SITE_URL else ""
    value = str(value)[:200] if value not in (None, "") else "—"
    return (f"Alert “{alert.name}” {head}: {what}. Value now: {value}.\n"
            f"Query: {alert.query.name}{(' ' + link) if link else ''}")


def send(alert, message):
    """Email + Slack. -> {destination: "sent" | error text}. Never raises."""
    result = {}
    emails = parse_emails(alert.emails) if alert.emails else []
    if emails:
        try:
            send_mail(f"[Simple Dash] {message.splitlines()[0]}"[:200], message, None, emails, fail_silently=False)
            result["email"] = "sent"
        except Exception as e:                                # noqa: BLE001
            result["email"] = f"failed: {e.__class__.__name__}"
            log.warning("alert #%s email failed: %s", alert.pk, e)
    for i, url in enumerate(parse_slack(alert.slack_urls) if alert.slack_urls else []):
        status = "failed"
        for attempt in range(2):                               # one retry
            try:
                r = requests.post(url, json={"text": slack_text(message)}, timeout=10, allow_redirects=False)
                status = "sent" if r.status_code < 300 else f"failed: HTTP {r.status_code}"
                if r.status_code < 500:
                    break
            except requests.RequestException as e:
                status = f"failed: {e.__class__.__name__}"
        result[f"slack{i + 1}"] = status
    return result


def check(alert, data, now=None):
    now = now or timezone.now()
    state, value = evaluate(alert, data)
    notify = _should_notify(alert, state, now)
    delivered = {}
    if notify:
        delivered = send(alert, describe(alert, state, value))
    if notify or state != alert.state:
        AlertEvent.objects.create(alert=alert, alert_name=alert.name, state=state, value=value[:200],
                                  message=describe(alert, state, value), delivered=delivered)
    fields = {"state": state, "last_checked_at": now}
    if alert.op != "no_rows":
        fields["last_value"] = value[:200]
    if notify:
        fields["last_notified_at"] = now
    Alert.objects.filter(pk=alert.pk).update(**fields)
    return state


def owner_ok(alert):
    """Alerts of people who were turned off or lost Analyst rights stop sending."""
    owner = alert.owner
    return owner is not None and owner.is_active and owner.has_perm("dash.run_adhoc")


def check_all(query, data):
    for alert in query.alerts.filter(active=True).select_related("owner"):
        if not owner_ok(alert):
            continue
        try:
            check(alert, data)
        except Exception:                                      # noqa: BLE001 - one alert never breaks others
            log.exception("alert #%s failed", alert.pk)


def check_failed(query, error):
    """The query itself failed: alerts become 'unknown' (logged once, no notification)."""
    for alert in query.alerts.filter(active=True).exclude(state="unknown"):
        AlertEvent.objects.create(alert=alert, alert_name=alert.name, state="unknown",
                                  message=f"The query failed: {error}"[:2000])
        Alert.objects.filter(pk=alert.pk).update(state="unknown", last_checked_at=timezone.now())
