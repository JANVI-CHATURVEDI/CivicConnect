from django.urls import include, path
from django.views.generic import TemplateView
from rest_framework.routers import DefaultRouter

from . import views
from .api import ReportViewSet, StatsView
from .channels.webhook import telegram_webhook

router = DefaultRouter()
router.register(r"reports", ReportViewSet, basename="api-reports")

urlpatterns = [
    path("", views.home, name="home"),
    path("guide/", TemplateView.as_view(template_name="site_guide.html"), name="site_guide"),
    path("faq/", TemplateView.as_view(template_name="site_faq.html"), name="site_faq"),
    path("privacy/", TemplateView.as_view(template_name="site_privacy.html"), name="site_privacy"),
    path("terms/", TemplateView.as_view(template_name="site_terms.html"), name="site_terms"),
    path("healthz", views.healthz, name="healthz"),
    path("health", views.healthz, name="health"),
    path("readyz", views.readyz, name="readyz"),
    path("signup/", views.signup, name="signup"),
    path("report/new/", views.new, name="new"),
    path("reports/", views.mine, name="mine"),
    path("profile/", views.profile, name="profile"),
    path("reports/<int:pk>/", views.detail, name="detail"),
    # Telegram channel endpoints
    path(
        "channels/telegram/connect/",
        views.connect_telegram,
        name="connect_telegram",
    ),
    path(
        "channels/telegram/webhook/<str:webhook_path_secret>/",
        telegram_webhook,
        name="telegram_webhook",
    ),
    path("reports/<int:pk>/summary/", views.report_summary, name="report_summary"),
    path("reports/<int:pk>/edit/", views.edit_report, name="edit_report"),
    path(
        "reports/<int:pk>/withhold-public-photo/",
        views.withhold_public_photo,
        name="withhold_public_photo",
    ),
    path(
        "reports/<int:pk>/resolution-photo/",
        views.upload_resolution_photo,
        name="upload_resolution_photo",
    ),
    path(
        "reports/<int:pk>/recheck-resolution/",
        views.rerun_resolution_check,
        name="rerun_resolution_check",
    ),
    path("reports/<int:pk>/delete/", views.delete_report, name="delete_report"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("dashboard/export/", views.export_csv, name="export_csv"),
    path("dashboard/bulk/", views.bulk_update, name="bulk_update"),
    path("clusters/<int:pk>/accept/", views.accept_cluster, name="accept_cluster"),
    path("clusters/<int:pk>/reject/", views.reject_cluster, name="reject_cluster"),
    path(
        "clusters/<int:pk>/remove-report/",
        views.remove_cluster_report,
        name="remove_cluster_report",
    ),
    path(
        "clusters/<int:pk>/apply/",
        views.apply_cluster_action,
        name="apply_cluster_action",
    ),
    path(
        "cluster-suggestions/<int:pk>/accept/",
        views.accept_cluster_suggestion,
        name="accept_cluster_suggestion",
    ),
    path(
        "cluster-suggestions/<int:pk>/reject/",
        views.reject_cluster_suggestion,
        name="reject_cluster_suggestion",
    ),
    path("console/", views.console, name="console"),
    path("dashboard/map-data/", views.dashboard_map_data, name="dashboard_map_data"),
    path("analytics/", views.analytics, name="analytics"),
    path("transparency/", views.civic_pulse, name="public_reports"),
    path("transparency/reports/", views.public_report_directory, name="public_report_directory"),
    path("transparency/equity/", views.equity_transparency, name="equity_transparency"),
    path("transparency/report/<int:pk>/", views.public_report_preview, name="public_report_preview"),
    path("api/public-map-data/", views.public_map_data, name="public_map_data"),
    path("api/analyst/", views.analyst_api, name="analyst_api"),
    path("manage-admins/", views.manage_admins, name="manage_admins"),
    path("manage-admins/<int:user_id>/demote/", views.demote_admin, name="demote_admin"),
    path("manage-admins/<int:user_id>/edit/", views.edit_admin, name="edit_admin"),
    path("api/get-address/", views.get_address, name="get_address"),
    path("api/ai-suggest/", views.ai_suggest, name="ai_suggest"),
    path("api/ai/quick-draft/", views.quick_draft_api, name="quick_draft_api"),
    path(
        "api/copilot/<int:report_id>/summary/",
        views.copilot_summary_api,
        name="copilot_summary_api",
    ),
    path(
        "api/copilot/<int:report_id>/reply/",
        views.copilot_reply_api,
        name="copilot_reply_api",
    ),
    path(
        "api/copilot/<int:report_id>/resolution-note/",
        views.copilot_resolution_note_api,
        name="copilot_resolution_note_api",
    ),
    path("api/copilot/my-route/", views.copilot_my_route_api, name="copilot_my_route_api"),
    path("api/assistant/", views.assistant_api, name="assistant_api"),
    path("api/briefing/", views.briefing_api, name="briefing_api"),
    path("api/ai-status/<int:pk>/", views.ai_status_api, name="ai_status_api"),
    path("api/translate/", views.translate_api, name="translate_api"),
    path("api/ai-jobs/<int:pk>/", views.ai_job_api, name="ai_job_api"),
    path("api/notifications/", views.notifications_api, name="notifications_api"),
    path("api/stats/", StatsView.as_view(), name="api_stats"),
    path("api/", include(router.urls)),
    path("success/<int:pk>/", views.success, name="success"),
    path("reports/<int:pk>/comment/", views.add_comment, name="add_comment"),
    path("reports/<int:pk>/vote/", views.vote_report, name="vote_report"),
    path("reports/<int:pk>/status/", views.update_status, name="update_status"),
    path("reports/<int:pk>/safety-ack/", views.safety_ack, name="safety_ack"),
    path("reports/<int:pk>/safety-downgrade/", views.safety_downgrade, name="safety_downgrade"),
    path("reports/<int:pk>/assign/", views.assign_report, name="assign_report"),
    path("reports/<int:pk>/suggest-assignee/", views.suggest_assignee, name="suggest_assignee"),
    path("reports/<int:pk>/confirm/", views.confirm_report, name="confirm_report"),
    path("reports/<int:pk>/reopen/", views.reopen_report, name="reopen_report"),
    path("my-tasks/", views.my_tasks, name="my_tasks"),
    path("notifications/", views.notifications, name="notifications"),
    path("notifications/read/", views.mark_notifications_read, name="mark_notifications_read"),
]
