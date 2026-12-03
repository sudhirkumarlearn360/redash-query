"""Data sources: the MySQL servers people query. (Phase 1: the single source from MYSQL_* settings.)"""
from dataclasses import dataclass

from django.conf import settings


@dataclass
class EnvSource:
    name: str = "Default"


def active_sources():
    return [EnvSource()]


def test_connection(source):
    """Connect, count databases, and warn when the login can do more than read."""
    from . import runner
    rows = runner._meta("SELECT VERSION()")
    dbs = runner.list_databases(refresh=True)
    warning = ""
    user = settings.TARGET_DB["user"]
    if user == "root":
        warning = "connects as root: use a SELECT-only user in production"
    else:
        grants = " ".join(r[0] for r in runner._meta("SHOW GRANTS"))
        if any(w in grants.upper() for w in ("ALL PRIVILEGES", "INSERT", "UPDATE", "DELETE", "DROP")):
            warning = "this login can change data: grant SELECT only"
    return {"version": f"MySQL {rows[0][0]}", "databases": len(dbs), "warning": warning}
