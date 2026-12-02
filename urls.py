from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import path

from dash import views

urlpatterns = [
    path("admin/", admin.site.urls),
    path("login/", auth_views.LoginView.as_view(redirect_authenticated_user=True), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("", views.dashboard_list, name="dashboards"),
    path("dashboards/new/", views.dashboard_new, name="dashboard_new"),
    path("dashboards/<int:pk>/", views.board, name="board"),
    path("dashboards/<int:pk>/settings/", views.board_update, name="board_update"),
    path("dashboards/<int:pk>/publish/", views.board_publish, name="board_publish"),
    path("dashboards/<int:pk>/delete/", views.board_delete, name="board_delete"),
    path("dashboards/<int:pk>/reorder/", views.board_reorder, name="board_reorder"),
    path("dashboards/<int:pk>/widgets/add/", views.widget_add, name="widget_add"),
    path("dashboards/<int:pk>/widgets/<int:wid>/", views.widget_update, name="widget_update"),
    path("dashboards/<int:pk>/widgets/<int:wid>/remove/", views.widget_remove, name="widget_remove"),
    path("query/<int:pk>/add-to-dashboard/", views.add_to_dashboard, name="add_to_dashboard"),
    path("queries/", views.query_list, name="queries"),
    path("history/", views.history, name="history"),
    path("history/downloads/", views.download_history, name="download_history"),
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
    path("api/query/<int:pk>/download/", views.download_saved, name="download_saved"),
    path("api/download/", views.download_adhoc, name="download_adhoc"),
    path("api/databases/", views.databases, name="databases"),
    path("api/schema/<str:db>/", views.schema, name="schema"),
]
