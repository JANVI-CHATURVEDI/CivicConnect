from django import forms
from django.contrib import admin
from django.db import transaction

from . import privacy_blur, services
from .models import AIAnalysis, Comment, Notification, Profile, Report, StatusEvent, Vote
from .uploads import validate_and_clean_image


class ReportAdminForm(forms.ModelForm):
    """Keep the admin from creating a report with no state."""

    class Meta:
        model = Report
        fields = "__all__"

    def clean_state(self):
        state = (self.cleaned_data.get("state") or "").strip()
        if not state:
            raise forms.ValidationError("Choose a state so this report reaches the right staff.")
        return state

    def clean(self):
        data = super().clean()
        if not self.instance._state.adding or "image" in self.errors:
            return data
        photo, _, error = validate_and_clean_image(data.get("image"))
        if not photo:
            self.add_error("image", error or "Attach a photo of the issue before submitting.")
            return data
        error, pending = services.check_submission_photos(
            [photo], data.get("title", ""), data.get("description", "")
        )
        if error and not pending:
            self.add_error("image", error)
        else:
            data["image"] = photo
            self.instance.photo_check_status = "pending" if pending else "checked"
        return data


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
    readonly_fields = (
        "image_preview",
        "image",
        "image_thumb",
        "public_image",
        "public_image_status",
        "photo_check_status",
        "photo_check_note",
        "status",
        "resolved_at",
        "sla_due",
        "assigned_to",
        "duplicate_of",
        "routing_issue",
        "unassigned_escalated_sla",
    )
    list_per_page = 25

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)
        if obj is not None:
            return (*fields, "state", "latitude", "longitude", "priority")
        return tuple(field for field in fields if field != "image")

    def save_model(self, request, obj, form, change):
        if not change:
            analysis = services.analyze_for_report(obj)
            services.apply_analysis(obj, analysis)
            services.persist_new_report(obj, actor=request.user, analysis=analysis, award_points=False)
            if obj.photo_check_status == "checked":
                transaction.on_commit(lambda: privacy_blur.schedule_public_image(obj.pk))
            return
        with transaction.atomic():
            locked = Report.objects.select_for_update().get(pk=obj.pk)
            fields = set(form.changed_data)
            for field in fields:
                setattr(locked, field, getattr(obj, field))
            if fields:
                locked.save(update_fields=fields | {"updated_at"})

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
