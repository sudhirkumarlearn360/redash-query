from django.contrib import admin

from .models import Query

admin.site.register(Query, list_display=["name", "chart", "on_dashboard", "position", "updated"])
