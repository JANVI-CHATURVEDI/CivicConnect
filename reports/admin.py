from django import forms
from django.contrib import admin

from .models import AIAnalysis, Comment, Notification, Profile, Report, StatusEvent, Vote


class ReportAdminForm(forms.ModelForm):
    """Keep the admin from creating a report with no state."""

    class Meta:
        model = Report
        fields = "__all__"

    def clean_state(self):
        state = (self.cleaned_data.get("state") or "").strip()
        if not state:
            raise forms.ValidationError(
                "Choose a state so this report reaches the right staff."
            )
        return state


@admin.register(Report)
class ReportAdmin(admin.ModelAdmin):
    form = ReportAdminForm
    list_display = (
        "id",
        "title",
        "category",
        "priority",
        "priority_score",
        "ai_source",
        "department",
        "state",
        "status",
        "assigned_to",
        "citizen",
        "created_at",
    )
    list_filter = ("category", "priority", "status", "department", "state")
    search_fields = ("title", "description", "address")
    date_hierarchy = "created_at"
    list_editable = ()
    # Status/lifecycle fields must go through reports.lifecycle + StatusEvent,
    # never a changelist or admin form bypass.
    readonly_fields = ("image_preview", "status", "resolved_at", "sla_due", "assigned_to", "duplicate_of")
    list_per_page = 25

    def image_preview(self, obj):
        from django.utils.html import format_html

        if obj.image:
            return format_html('<img src="{}" style="max-height:120px;border-radius:8px;" />', obj.image.url)
        return "—"

    image_preview.short_description = "Photo"


@admin.register(Comment)
class CommentAdmin(admin.ModelAdmin):
    list_display = ("id", "report", "user", "internal_only", "created_at")


@admin.register(Vote)
class VoteAdmin(admin.ModelAdmin):
    list_display = ("id", "report", "user", "created_at")


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "role", "state", "department", "points")
    list_filter = ("role", "state")


@admin.register(StatusEvent)
class StatusEventAdmin(admin.ModelAdmin):
    list_display = ("id", "report", "old_status", "new_status", "actor", "created_at")


@admin.register(AIAnalysis)
class AIAnalysisAdmin(admin.ModelAdmin):
    list_display = ("id", "report", "source", "model", "latency_ms", "confidence", "created_at")


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "report", "read", "created_at")
