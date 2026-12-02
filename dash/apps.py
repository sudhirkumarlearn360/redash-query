from django.apps import AppConfig


class DashConfig(AppConfig):
    name = "dash"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from . import audit
        audit.connect()
