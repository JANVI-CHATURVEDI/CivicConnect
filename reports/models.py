from django.conf import settings
from django.contrib.auth.models import User
from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.utils import timezone

from .constants import ROLES, SAFETY_TYPES, STATES
from .uploads import delete_upload_after_commit


def supported_language_choices():
    labels = getattr(settings, "LANGUAGE_LABELS", {})
    return [(code, labels.get(code, code)) for code in getattr(settings, "SUPPORTED_LANGUAGES", ("en",))]


class Report(models.Model):
    CATEGORIES = [
        ("road", "Road Damage"),
        ("water", "Water Leakage"),
        ("garbage", "Garbage Overflow"),
        ("light", "Broken Streetlight"),
        ("tree", "Fallen Tree"),
        ("manhole", "Open Manhole"),
        ("traffic", "Traffic Signal"),
        ("other", "Other Hazard"),
    ]
    STATUS = [
        ("reported", "Reported"),
        ("acknowledged", "Acknowledged"),
        ("assigned", "Assigned"),
        ("progress", "In Progress"),
        ("resolved", "Resolved"),
        ("confirmed", "Citizen Confirmed"),
        ("reopened", "Reopened"),
    ]
    PRIORITY = [
        ("low", "Low"),
        ("medium", "Medium"),
        ("high", "High"),
        ("critical", "Critical"),
    ]
    citizen = models.ForeignKey(User, on_delete=models.CASCADE)
    submission_key = models.UUIDField(null=True, blank=True, editable=False)
    title = models.CharField(max_length=160)
    description = models.TextField()
    category = models.CharField(max_length=20, choices=CATEGORIES)
    priority = models.CharField(max_length=10, choices=PRIORITY, default="medium")
    resident_urgency = models.CharField(max_length=10, choices=PRIORITY, blank=True)
    priority_score = models.PositiveSmallIntegerField(default=50)
    priority_reasons = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=14, choices=STATUS, default="reported")
    image = models.ImageField(upload_to="reports/", blank=True, null=True)
    image_thumb = models.ImageField(upload_to="reports/thumbs/", blank=True, null=True)
    photo_check_status = models.CharField(
        max_length=10,
        choices=[
            ("pending", "Photo check pending"),
            ("checked", "Photo checked"),
            ("rejected", "Photo rejected"),
        ],
        blank=True,
        db_index=True,
    )
    photo_check_note = models.CharField(max_length=255, blank=True)
    resolution_image = models.ImageField(upload_to="reports/resolved/", blank=True, null=True)
    resolution_lat = models.DecimalField(max_digits=10, decimal_places=7, blank=True, null=True)
    resolution_lng = models.DecimalField(max_digits=10, decimal_places=7, blank=True, null=True)
    public_image = models.ImageField(upload_to="public/", blank=True, null=True)
    public_image_status = models.CharField(
        max_length=10,
        choices=[
            ("pending", "Pending"),
            ("ready", "Ready"),
            ("withheld", "Withheld"),
        ],
        default="pending",
    )
    blur_count = models.PositiveSmallIntegerField(default=0)
    latitude = models.DecimalField(max_digits=10, decimal_places=7)
    longitude = models.DecimalField(max_digits=10, decimal_places=7)
    address = models.CharField(max_length=255, blank=True)
    state = models.CharField(max_length=30, choices=STATES, blank=True)
    routing_issue = models.CharField(
        max_length=16,
        choices=[
            ("mismatch", "Pin and selected state differ"),
            ("unclear", "State could not be verified"),
            ("unsupported", "Pin is outside a supported jurisdiction"),
        ],
        blank=True,
        db_index=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    sla_due = models.DateTimeField(null=True, blank=True)
    risk_notified_at = models.DateTimeField(null=True, blank=True)
    unassigned_escalated_sla = models.DateTimeField(null=True, blank=True, editable=False)
    safety_critical = models.BooleanField(default=False, db_index=True)
    safety_type = models.CharField(max_length=24, choices=SAFETY_TYPES, blank=True)
    safety_ack_at = models.DateTimeField(null=True, blank=True)
    safety_ack_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="safety_ack_reports",
    )
    safety_escalated_at = models.DateTimeField(null=True, blank=True)
    safety_escalated_again_at = models.DateTimeField(null=True, blank=True)

    department = models.CharField(max_length=80, blank=True)
    assigned_to = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="assigned_reports"
    )
    ai_priority_suggested = models.CharField(max_length=10, blank=True)
    ai_source = models.CharField(max_length=10, blank=True)
    needs_review = models.BooleanField(default=False)
    flag_reason = models.CharField(max_length=120, blank=True)
    duplicate_of = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="duplicates"
    )
    cluster = models.ForeignKey(
        "IssueCluster",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reports",
    )
    action_brief = models.TextField(blank=True)
    rating = models.PositiveSmallIntegerField(null=True, blank=True)
    rating_feedback = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status"]),
            models.Index(fields=["priority"]),
            models.Index(fields=["state"]),
            models.Index(fields=["created_at"]),
            models.Index(fields=["category"]),
            models.Index(fields=["latitude", "longitude"]),
            models.Index(fields=["assigned_to", "status"]),
            models.Index(fields=["state", "status", "created_at"]),
            models.Index(fields=["category", "status", "created_at"]),
            models.Index(fields=["status", "sla_due"]),
            models.Index(fields=["needs_review"]),
            models.Index(fields=["public_image_status"]),
            models.Index(fields=["risk_notified_at"]),
            models.Index(fields=["safety_critical", "safety_ack_at"]),
        ]
        constraints = [
            models.UniqueConstraint(fields=["citizen", "submission_key"], name="report_unique_submission"),
            models.CheckConstraint(
                condition=models.Q(priority_score__gte=0, priority_score__lte=100),
                name="report_priority_score_range",
            ),
            models.CheckConstraint(
                condition=models.Q(rating__isnull=True) | models.Q(rating__gte=1, rating__lte=5),
                name="report_rating_range",
            ),
            models.CheckConstraint(
                condition=models.Q(latitude__gte=-90, latitude__lte=90),
                name="report_latitude_range",
            ),
            models.CheckConstraint(
                condition=models.Q(longitude__gte=-180, longitude__lte=180),
                name="report_longitude_range",
            ),
        ]

    def __str__(self):
        return f"#{self.id} {self.title}"

    @property
    def public_title(self):
        from .ai.privacy import public_title

        return public_title(self.title)

    @property
    def is_overdue(self):
        from django.utils import timezone

        return bool(
            self.sla_due and self.status not in ("resolved", "confirmed") and timezone.now() > self.sla_due
        )


class ReportPhoto(models.Model):
    """Additional photos submitted with a report (second and later images)."""

    report = models.ForeignKey(Report, on_delete=models.CASCADE, related_name="photos")
    image = models.ImageField(upload_to="reports/extra/")
    image_thumb = models.ImageField(upload_to="reports/thumbs/", blank=True, null=True)
    ai_status = models.CharField(max_length=12, default="match")
    ai_summary = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"Photo for report #{self.report_id}"


class Profile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    role = models.CharField(max_length=12, choices=ROLES, default="citizen")
    state = models.CharField(max_length=30, choices=STATES, blank=True)
    department = models.CharField(max_length=80, blank=True)
    phone = models.CharField(max_length=20, blank=True)
    sms_opt_in = models.BooleanField(default=False)
    preferred_language = models.CharField(
        max_length=5,
        choices=supported_language_choices(),
        default="en",
    )
    points = models.PositiveIntegerField(default=0)

    def __str__(self):
        return f"{self.user.username} ({self.role})"


class Comment(models.Model):
    report = models.ForeignKey(Report, on_delete=models.CASCADE, related_name="comments")
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    text = models.TextField()
    body_original = models.TextField(blank=True, default="")
    body_translated = models.TextField(blank=True, default="")
    body_translated_lang = models.CharField(max_length=5, blank=True, default="")
    internal_only = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def original_text(self):
        return self.body_original or self.text

    def __str__(self):
        return f"Comment by {self.user.username} on Report #{self.report.id}"


class Vote(models.Model):
    report = models.ForeignKey(Report, on_delete=models.CASCADE, related_name="votes")
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["report", "user"], name="unique_report_vote")]

    def __str__(self):
        return f"{self.user.username} voted for Report #{self.report.id}"


class StatusEvent(models.Model):
    report = models.ForeignKey(Report, on_delete=models.CASCADE, related_name="timeline")
    old_status = models.CharField(max_length=14, blank=True)
    new_status = models.CharField(max_length=14)
    actor = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return f"#{self.report_id} {self.old_status}->{self.new_status}"

    def get_new_status_display(self):
        return dict(Report.STATUS).get(self.new_status, self.new_status.replace("_", " ").title())

    def get_old_status_display(self):
        if not self.old_status:
            return ""
        return dict(Report.STATUS).get(self.old_status, self.old_status.replace("_", " ").title())


class AIAnalysis(models.Model):
    report = models.ForeignKey(
        Report, on_delete=models.CASCADE, related_name="analyses", null=True, blank=True
    )
    content_hash = models.CharField(max_length=64, blank=True, db_index=True)
    source = models.CharField(max_length=10, default="rules")
    model = models.CharField(max_length=80, blank=True)
    latency_ms = models.PositiveIntegerField(default=0)
    confidence = models.FloatField(default=0.0)
    payload = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["report", "created_at"])]

    def __str__(self):
        return f"AIAnalysis {self.id} ({self.source})"


class AIJob(models.Model):
    """Tracked AI work item, owned by the user who requested it."""

    STATUS = [
        ("queued", "Queued"),
        ("running", "Running"),
        ("done", "Done"),
        ("failed", "Failed"),
    ]
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="ai_jobs")
    feature = models.CharField(max_length=40)
    report = models.ForeignKey(
        Report, on_delete=models.SET_NULL, null=True, blank=True, related_name="ai_jobs"
    )
    status = models.CharField(max_length=10, choices=STATUS, default="queued")
    result = models.JSONField(default=dict, blank=True)
    error = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "-created_at"]),
            models.Index(fields=["status"]),
            models.Index(fields=["feature", "created_at"]),
        ]

    def __str__(self):
        return f"AIJob {self.id} ({self.feature}, {self.status})"


class ResolutionCheck(models.Model):
    """Automated after-photo check. A suggestion for staff, never a status change."""

    VERDICTS = [
        ("verified", "Verified"),
        ("suspicious", "Suspicious"),
        ("inconclusive", "Inconclusive"),
        ("not_run", "Not run"),
    ]
    SOURCES = [
        ("gemini", "Language model + rules"),
        ("rules", "Rules fallback"),
    ]
    report = models.ForeignKey(Report, on_delete=models.CASCADE, related_name="resolution_checks")
    verdict = models.CharField(max_length=12, choices=VERDICTS, default="not_run")
    confidence = models.FloatField(default=0.0)
    same_place = models.BooleanField(null=True, blank=True)
    problem_fixed = models.BooleanField(null=True, blank=True)
    gps_distance_m = models.FloatField(null=True, blank=True)
    reasons = models.JSONField(default=list, blank=True)
    remaining_hazards = models.TextField(blank=True)
    source = models.CharField(max_length=10, choices=SOURCES, default="rules")
    model = models.CharField(max_length=80, blank=True)
    latency_ms = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["report", "-created_at"])]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(confidence__gte=0.0, confidence__lte=1.0),
                name="resolution_confidence_range",
            ),
            models.CheckConstraint(
                condition=models.Q(gps_distance_m__isnull=True) | models.Q(gps_distance_m__gte=0),
                name="resolution_gps_distance_nonnegative",
            ),
        ]

    def __str__(self):
        return f"ResolutionCheck {self.id} for #{self.report_id}: {self.verdict}"


class CopilotDraft(models.Model):
    """A staff-only AI/template draft. It is never sent automatically."""

    KINDS = [
        ("summary", "Thread summary"),
        ("reply", "Citizen reply"),
        ("resolution_note", "Resolution note"),
    ]
    SOURCES = [
        ("gemini", "Language model"),
        ("template", "Template"),
    ]
    report = models.ForeignKey(Report, on_delete=models.CASCADE, related_name="copilot_drafts")
    kind = models.CharField(max_length=20, choices=KINDS)
    text = models.TextField()
    source = models.CharField(max_length=10, choices=SOURCES, default="template")
    created_by = models.ForeignKey(User, on_delete=models.CASCADE, related_name="copilot_drafts")
    created_at = models.DateTimeField(auto_now_add=True)
    used = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["report", "kind", "-created_at"]),
            models.Index(fields=["created_by", "-created_at"]),
        ]

    def __str__(self):
        return f"CopilotDraft {self.id} ({self.kind}, {self.source}) for #{self.report_id}"


class PublicBriefing(models.Model):
    """A weekly public summary computed from public aggregate data only."""

    SOURCES = [
        ("gemini", "Language model"),
        ("template", "Template"),
    ]
    week_start = models.DateField(unique=True)
    text = models.TextField()
    numbers = models.JSONField(default=dict, blank=True)
    source = models.CharField(max_length=10, choices=SOURCES, default="template")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-week_start"]

    def __str__(self):
        return f"Public briefing {self.week_start.isoformat()} ({self.source})"


class HotspotSnapshot(models.Model):
    """Top 0.01-degree cell/month drainage or waterlogging counts."""

    month = models.DateField()
    cell_lat = models.DecimalField(max_digits=6, decimal_places=2)
    cell_lng = models.DecimalField(max_digits=6, decimal_places=2)
    count = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-count", "month", "cell_lat", "cell_lng"]
        indexes = [
            models.Index(fields=["month"]),
            models.Index(fields=["-count"]),
        ]

    def __str__(self):
        return f"{self.month.isoformat()} {self.cell_lat},{self.cell_lng} ({self.count})"


class EquitySnapshot(models.Model):
    """Aggregate fix-time comparison for one state or coarse 0.05-degree cell."""

    SCOPE = [
        ("state", "State"),
        ("cell", "Grid cell"),
    ]
    LABELS = [
        ("faster", "Faster than typical"),
        ("no_clear", "No clear difference"),
        ("slower", "Slower than typical"),
    ]
    computed_at = models.DateTimeField(default=timezone.now)
    scope = models.CharField(max_length=10, choices=SCOPE)
    key = models.CharField(max_length=64)
    n_reports = models.PositiveIntegerField()
    ratio = models.FloatField()
    ci_low = models.FloatField(null=True, blank=True)
    ci_high = models.FloatField(null=True, blank=True)
    label = models.CharField(max_length=10, choices=LABELS)

    class Meta:
        ordering = ["-computed_at", "scope", "key"]
        indexes = [
            models.Index(fields=["computed_at"]),
            models.Index(fields=["scope", "key"]),
        ]

    def __str__(self):
        return f"{self.scope}:{self.key} ({self.label}, n={self.n_reports})"


class TextTranslation(models.Model):
    """Cached translation keyed by source text hash and language pair."""

    content_hash = models.CharField(max_length=64)
    source_lang = models.CharField(max_length=5)
    target_lang = models.CharField(max_length=5)
    text = models.TextField()
    source = models.CharField(max_length=10, default="gemini")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["content_hash", "source_lang", "target_lang"],
                name="unique_text_translation",
            )
        ]
        indexes = [
            models.Index(fields=["source_lang", "target_lang"]),
        ]

    def __str__(self):
        return f"Translation {self.source_lang}->{self.target_lang} ({self.content_hash[:8]})"


class IssueCluster(models.Model):
    """Staff-approved group of reports describing one root-cause issue.

    A proposed cluster has ``confirmed_by``/``confirmed_at`` empty until a
    staff member accepts it. Detection never links reports on its own.
    """

    STATUS = [
        ("open", "Open"),
        ("closed", "Closed"),
    ]
    title = models.CharField(max_length=160)
    summary = models.TextField(blank=True)
    category = models.CharField(max_length=20, choices=Report.CATEGORIES)
    state = models.CharField(max_length=30, choices=STATES, blank=True)
    centre_lat = models.DecimalField(max_digits=10, decimal_places=7, blank=True, null=True)
    centre_lng = models.DecimalField(max_digits=10, decimal_places=7, blank=True, null=True)
    status = models.CharField(max_length=10, choices=STATUS, default="open")
    created_at = models.DateTimeField(auto_now_add=True)
    confirmed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="confirmed_clusters",
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)
    primary_report = models.ForeignKey(
        Report,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="primary_for_clusters",
    )

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["status"]),
            models.Index(fields=["state", "category"]),
        ]

    def __str__(self):
        return f"IssueCluster #{self.id} {self.title[:60]}"


class ClusterSuggestion(models.Model):
    """A detected report-to-cluster link awaiting a staff decision."""

    STATUS = [
        ("pending", "Pending"),
        ("accepted", "Accepted"),
        ("rejected", "Rejected"),
    ]
    cluster = models.ForeignKey(
        IssueCluster,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="suggestions",
    )
    report = models.ForeignKey(
        Report,
        on_delete=models.CASCADE,
        related_name="cluster_suggestions",
    )
    score = models.FloatField(default=0.0)
    status = models.CharField(max_length=10, choices=STATUS, default="pending")
    decided_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="decided_cluster_suggestions",
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["report", "cluster"],
                name="unique_cluster_suggestion",
            )
        ]
        indexes = [
            models.Index(fields=["status"]),
            models.Index(fields=["report"]),
            models.Index(fields=["cluster", "status"]),
        ]

    def __str__(self):
        return f"ClusterSuggestion #{self.id} report #{self.report_id} -> cluster #{self.cluster_id}"


class Notification(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="notifications")
    report = models.ForeignKey(Report, on_delete=models.CASCADE, null=True, blank=True)
    message = models.CharField(max_length=255)
    read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "read"]),
        ]

    def __str__(self):
        return f"Notif for {self.user.username}: {self.message[:40]}"


class ChannelLink(models.Model):
    """Link between a Django user and a Telegram chat identifier."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="telegram_links")
    channel = models.CharField(max_length=32, default="telegram")
    external_id = models.CharField(max_length=64)
    linked_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "channel", "external_id"],
                name="unique_user_channel_external",
            )
        ]
        indexes = [
            models.Index(fields=["external_id"]),
            models.Index(fields=["user"]),
        ]

    def __str__(self):
        return f"Telegram link for {self.user.username} (chat {self.external_id})"


class ChannelLinkCode(models.Model):
    """One-time linking code for Telegram account verification."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="telegram_link_codes")
    code = models.CharField(max_length=8)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "code"],
                name="unique_user_link_code",
            )
        ]
        indexes = [
            models.Index(fields=["expires_at"]),
            models.Index(fields=["used"]),
        ]

    def __str__(self):
        return f"Link code for {self.user.username}: {self.code}"


class ChannelSession(models.Model):
    """Conversation state session for a Telegram user."""

    channel = models.CharField(max_length=32, default="telegram")
    external_id = models.CharField(max_length=64)
    state = models.CharField(max_length=32, default="start")
    draft = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["channel", "external_id"],
                name="unique_channel_session",
            )
        ]
        indexes = [
            models.Index(fields=["channel", "external_id"]),
            models.Index(fields=["state"]),
            models.Index(fields=["updated_at"]),
        ]

    def __str__(self):
        return f"Session for chat {self.external_id} state={self.state}"


@receiver(post_delete, sender=Report)
def _delete_report_uploaded_files(sender, instance, using, **kwargs):
    for upload in (instance.image, instance.image_thumb, instance.resolution_image, instance.public_image):
        delete_upload_after_commit(upload, using=using)


@receiver(post_delete, sender=ReportPhoto)
def _delete_report_photo_files(sender, instance, using, **kwargs):
    for upload in (instance.image, instance.image_thumb):
        delete_upload_after_commit(upload, using=using)
