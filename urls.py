from django.contrib import admin
from django.urls import path

from dash import views

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", views.dashboard, name="dashboard"),
    path("queries/", views.query_list, name="queries"),
    path("history/", views.history, name="history"),
    path("query/new/", views.edit, name="new"),
    path("query/<int:pk>/", views.edit, name="edit"),
    path("query/<int:pk>/delete/", views.delete, name="delete"),
    path("query/<int:pk>/request-approval/", views.request_approval, name="request_approval"),
    path("query/<int:pk>/decide/", views.decide, name="decide"),
    path("approvals/", views.approvals_page, name="approvals"),
    path("api/run/", views.run_adhoc, name="run_adhoc"),
    path("api/analyze/", views.analyze, name="analyze"),
    path("api/analyze/ai/", views.analyze_ai, name="analyze_ai"),
    path("api/query/<int:pk>/", views.run_saved, name="run_saved"),
    path("api/databases/", views.databases, name="databases"),
    path("api/schema/<str:db>/", views.schema, name="schema"),
]
