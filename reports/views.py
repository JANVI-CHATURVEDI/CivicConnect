import csv
import json
import logging
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login as auth_login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.contrib.auth.views import LoginView
from django.contrib.staticfiles import finders
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count, DurationField, ExpressionWrapper, F, Q
from django.db.models.functions import TruncDate
from django.http import Http404, HttpResponse, HttpResponseForbidden, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from . import analyst as analyst_ai
from . import (
    clustering,
    copilot_routes,
    equity,
    geocode,
    prediction,
    privacy_blur,
    public,
    resolution_verify,
    safety,
    services,
)
from . import notifications as notifier
from . import permissions as perm
from .ai import copilot as copilot_ai
from .ai import quick_draft as quick_draft_ai
from .ai import translate as translate_ai
from .ai.flags import feature_enabled
from .ai.service import content_hash
from .constants import STATES
from .forms import CreateAdminForm, EditAdminForm, ProfileForm, ReportForm, SignupForm
from .lifecycle import InvalidTransition, allowed_transitions, sla_due_for, transition_report
from .models import (
    AIAnalysis,
    AIJob,
    ClusterSuggestion,
    Comment,
    CopilotDraft,
    HotspotSnapshot,
    IssueCluster,
    Notification,
    Profile,
    PublicBriefing,
    Report,
    ReportPhoto,
    StatusEvent,
    Vote,
)
from .ratelimit import client_ip, exceeded
from .roles import get_profile
from .uploads import make_thumbnail, validate_and_clean_image
from .validation import LocationRequired, parse_coordinates

log = logging.getLogger(__name__)
ESCALATION_HOURS = 48
CSV_MAX_ROWS = 5000


def _csv_safe(value):
    """Prefix formula-like text so spreadsheet apps treat it as data."""
    if isinstance(value, str) and value.lstrip(" \t\r\n").startswith(("=", "+", "-", "@")):
        return f"'{value}"
    return value


class RoleLoginView(LoginView):
    """Staff land on the dashboard, residents on home; a safe ?next= wins."""

    template_name = "login.html"

    def post(self, request, *args, **kwargs):
        username = (request.POST.get("username") or "").strip().lower()[:150]
        key = f"login:{client_ip(request)}:{username}"
        if exceeded(key, getattr(settings, "LOGIN_RATE_LIMIT", "20/5m")):
            form = self.get_form()
            form.add_error(None, "Too many sign-in attempts. Wait a few minutes and try again.")
            return self.render_to_response(self.get_context_data(form=form), status=429)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        response = super().form_valid(form)
        self.request.session.set_expiry(1209600 if self.request.POST.get("remember") else 0)
        return response

    def get_success_url(self):
        if self.get_redirect_url():
            return self.get_redirect_url()
        role = get_profile(self.request.user).role
        return reverse("dashboard") if role in ("admin", "superadmin", "officer") else reverse("home")


def _sla_due(priority, base=None):
    return sla_due_for(priority, base)


def _read_upload(upload):
    if not upload or not hasattr(upload, "read"):
        return None, None
    try:
        upload.seek(0)
        data = upload.read()
        upload.seek(0)
        return data, getattr(upload, "content_type", "image/jpeg")
    except (OSError, ValueError):
        return None, None


def _run_analysis_and_apply(report, image_bytes=None, image_mime_type=None, exclude_pk=None):
    analysis = services.analyze_for_report(
        report,
        image_bytes=image_bytes,
        image_mime_type=image_mime_type,
        exclude_pk=exclude_pk,
    )
    services.apply_analysis(report, analysis)
    return analysis


def _form_context(form, **extra):
    context = {
        "form": form,
        "states": STATES,
        "quick_report_enabled": feature_enabled("QUICK_REPORT"),
    }
    context.update(extra)
    return context


def _collect_uploaded_images(request):
    """Return every uploaded photo, supporting single or multi-file posts."""
    uploads = []
    seen = set()
    for key in ("image", "images", "photos", "extra_images"):
        for upload in request.FILES.getlist(key):
            marker = id(upload)
            if marker not in seen:
                seen.add(marker)
                uploads.append(upload)
    return uploads


def _clean_uploads(uploads):
    """Validate/clean all uploads. Return ``(cleaned_list, first_gps, error)``."""
    cleaned_list = []
    gps_hint = None
    for upload in uploads:
        cleaned, hint, error = validate_and_clean_image(upload)
        if error:
            return [], gps_hint, error
        if cleaned is not None:
            cleaned_list.append(cleaned)
            if hint and gps_hint is None:
                gps_hint = hint
    return cleaned_list, gps_hint, None


def _check_images_for_submission(cleaned_list, title, description, category=""):
    """Require AI confirmation that every uploaded photo shows a public issue.

    Returns ``(error_message, retry)``; ``(None, False)`` means every photo was
    checked and matched. No rules fallback title/category is used on failure.
    """
    transcript = f"{title or ''} {description or ''}".strip()
    retry_message = (
        "AI could not check the photo right now. Your draft and photo were kept. Please try again."
    )
    for index, cleaned in enumerate(cleaned_list):
        image_bytes, _mime = _read_upload(cleaned)
        if not image_bytes:
            return retry_message, True
        try:
            result = quick_draft_ai.generate_quick_draft(
                transcript=transcript,
                image_bytes=image_bytes,
                lang="en",
            )
        except Exception:
            log.exception("Image check failed before submission")
            return retry_message, True
        check = result.get("image_check")
        if check is None:
            # Older/mocked payloads may only include a draft.
            draft = result.get("draft") or {}
            verdict = str(draft.get("photo_match") or "").strip().lower()
            if verdict in ("mismatch", "unclear"):
                check = verdict
            elif draft.get("title") or draft.get("category"):
                check = "match"
            else:
                check = "error"
        if check == "match":
            continue
        if check in ("mismatch", "unclear"):
            message = result.get("message")
            if message:
                return message, False
            if check == "mismatch":
                return (
                    f"Photo {index + 1} does not show a public infrastructure problem. "
                    "Please send another photo.",
                    False,
                )
            return (
                f"Photo {index + 1} is unclear. Please send a clearer photo of the issue.",
                False,
            )
        return retry_message, True
    return None, False


def _save_extra_photos(report, cleaned_list, replace=False):
    """Store second and later photos after AI checks passed."""
    if replace:
        report.photos.all().delete()
    for cleaned in cleaned_list:
        cleaned.seek(0)
        photo = ReportPhoto(report=report, ai_status="match")
        photo.image.save(cleaned.name, cleaned, save=True)
        thumb = make_thumbnail(photo.image)
        if thumb:
            photo.image_thumb.save(f"thumb_photo_{photo.pk}.jpg", thumb, save=True)


def _record_analysis(report, analysis):
    services.record_analysis(report, analysis)


def _mark_progress(profile, amount=10):
    profile.points = (profile.points or 0) + amount
    profile.save(update_fields=["points"])


def home(request):
    video_path = "videos/civicconnect-walkthrough.mp4"
    qs = public.public_reports()
    month_start = timezone.localtime().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    stats = qs.aggregate(
        total=Count("id"),
        resolved_this_month=Count(
            "id", filter=Q(status__in=("resolved", "confirmed"), resolved_at__gte=month_start)
        ),
        resolved=Count("id", filter=Q(status__in=("resolved", "confirmed"))),
        in_progress=Count("id", filter=Q(status__in=("progress", "assigned", "acknowledged"))),
        avg=Avg(
            ExpressionWrapper(F("resolved_at") - F("created_at"), output_field=DurationField()),
            filter=Q(resolved_at__isnull=False),
        ),
        states=Count("state", filter=~Q(state=""), distinct=True),
    )
    total = stats["total"]
    resolved = stats["resolved"]
    avg_hours = round(stats["avg"].total_seconds() / 3600, 1) if stats["avg"] else None
    live_issues = list(
        qs.order_by("-created_at").only(
            "id",
            "title",
            "category",
            "state",
            "status",
            "created_at",
            "public_image",
            "public_image_status",
        )[:5]
    )
    voices = (
        qs.filter(status__in=("resolved", "confirmed"), rating__isnull=False)
        .exclude(rating_feedback="")
        .order_by("-rating", "-resolved_at")[:3]
    )
    latest_resolution = (
        qs.filter(status__in=("resolved", "confirmed"), resolved_at__isnull=False)
        .order_by("-resolved_at", "-pk")
        .first()
    )
    return render(
        request,
        "home.html",
        {
            "walkthrough_video": video_path if finders.find(video_path) else None,
            "live_issues": live_issues,
            "latest_resolution": latest_resolution,
            "live_update": latest_resolution or (live_issues[0] if live_issues else None),
            "voices": voices,
            "stats": {
                "total": total,
                "resolved": resolved,
                "resolved_this_month": stats["resolved_this_month"],
                "in_progress": stats["in_progress"],
                "avg_h": avg_hours,
                "states": stats["states"],
                "resolution_rate": round(100 * resolved / total) if total else 0,
            },
        },
    )


def signup(request):
    next_url = request.POST.get("next") if request.method == "POST" else request.GET.get("next")
    if not url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        next_url = ""
    if request.user.is_authenticated:
        return HttpResponseRedirect(next_url or reverse("home"))
    form = SignupForm(request.POST or None)
    context = {"form": form, "next": next_url}
    if request.method == "POST":
        if exceeded(
            f"signup:{client_ip(request)}",
            getattr(settings, "SIGNUP_RATE_LIMIT", "10/hour"),
        ):
            form.add_error(None, "Too many sign-up attempts. Try again later.")
            return render(request, "signup.html", context, status=429)
        if form.is_valid():
            user = form.save()
            auth_login(request, user)
            messages.success(request, "Your CivicConnect account is ready.")
            return HttpResponseRedirect(next_url or reverse("home"))
    return render(request, "signup.html", context)


@login_required
def new(request):
    initial = {}
    requested_category = request.GET.get("category")
    if requested_category in dict(Report.CATEGORIES):
        initial["category"] = requested_category
    uploads = _collect_uploaded_images(request)
    form = ReportForm(
        request.POST or None,
        request.FILES or None,
        initial=initial,
        uploads=uploads,
    )
    if request.method == "POST" and form.is_valid():
        if exceeded(
            f"report:{request.user.id}",
            getattr(settings, "REPORT_RATE_LIMIT", "30/hour"),
        ):
            form.add_error(None, "You're submitting reports too quickly. Try again later.")
            return render(request, "form.html", _form_context(form), status=429)
        form_image = form.cleaned_data.get("image")
        if not uploads and form_image:
            uploads = [form_image]
        cleaned_list, gps_hint, upload_error = _clean_uploads(uploads)
        if upload_error:
            form.add_error("image", upload_error)
            return render(request, "form.html", _form_context(form))
        report = form.save(commit=False)
        report.citizen = request.user
        other_issue = form.cleaned_data.get("other_issue", "").strip()
        if other_issue:
            report.description = (
                f"{report.description}\n\nAdditional detail: {other_issue}".strip()
                if report.description
                else other_issue
            )
        if gps_hint and not report.latitude:
            report.latitude, report.longitude = gps_hint
        try:
            report.latitude, report.longitude = parse_coordinates(report.latitude, report.longitude)
        except LocationRequired as exc:
            form.add_error("latitude", str(exc))
            return render(request, "form.html", _form_context(form))
        if cleaned_list:
            check_error, _retry = _check_images_for_submission(
                cleaned_list, report.title, report.description, report.category
            )
            if check_error:
                form.add_error("image", check_error)
                return render(request, "form.html", _form_context(form))
            report.image.save(cleaned_list[0].name, cleaned_list[0], save=False)
        # Run the optional external analysis outside the write transaction so a
        # slow model never holds a database lock.
        first_bytes, first_mime = _read_upload(cleaned_list[0]) if cleaned_list else (None, None)
        analysis = _run_analysis_and_apply(report, first_bytes, first_mime)
        try:
            services.persist_new_report(report, actor=request.user, analysis=analysis)
        except LocationRequired as exc:
            form.add_error("latitude", str(exc))
            return render(request, "form.html", _form_context(form))
        if cleaned_list:
            _save_thumbnail(report)
            _save_extra_photos(report, cleaned_list[1:])
            privacy_blur.schedule_public_image(report.pk)
        if analysis["duplicates"]:
            messages.warning(
                request,
                f"This may be similar to report #{analysis['duplicates'][0]['id']} nearby. "
                "A staff member will make the final call.",
            )
        return redirect("success", report.pk)
    return render(request, "form.html", _form_context(form))


def _save_thumbnail(report, overwrite=False):
    """Create a thumbnail; when replacing, drop the previous thumb file too."""
    old_name = report.image_thumb.name if report.image_thumb else ""
    thumb = make_thumbnail(report.image)
    if thumb:
        report.image_thumb.save(f"thumb_{report.pk}.jpg", thumb, save=True)
        if overwrite and old_name and old_name != report.image_thumb.name:
            delete_stored_file_name(report.image_thumb.storage, old_name)


def delete_stored_file_name(storage, name):
    try:
        storage.delete(name)
    except Exception:
        log.warning("Could not remove replaced upload %s", name)


@login_required
@require_GET
def ai_suggest(request):
    if not _ai_rate_ok(f"ai:{request.user.id}"):
        return JsonResponse({"success": False, "error": "Too many suggestions. Try again later."}, status=429)
    title = (request.GET.get("title") or "").strip()[:160]
    description = (request.GET.get("description") or "").strip()[:4000]
    category = (request.GET.get("category") or "").strip()
    lat = request.GET.get("lat") or None
    lon = request.GET.get("lon") or None
    if not (title or description):
        return JsonResponse({"success": True, "empty": True})
    digest = content_hash(title, description, category, lat, lon)
    cached = cache.get(f"ai_suggest:{digest}")
    if cached:
        return JsonResponse({"success": True, "cached": True, **cached})
    from .ai.service import analyze_report as analyze_suggestion

    analysis = analyze_suggestion(
        title=title, description=description, category=category, latitude=lat, longitude=lon
    )
    cache.set(
        f"ai_suggest:{digest}",
        analysis,
        getattr(settings, "AI_SUGGEST_CACHE_TIMEOUT", 600),
    )
    return JsonResponse({"success": True, **analysis})


def _ai_rate_ok(key):
    rate = getattr(settings, "AI_SUGGEST_RATE_LIMIT", "30/h")
    return not exceeded(key, rate)


def success(request, pk):
    report = get_object_or_404(Report, pk=pk)
    if not request.user.is_authenticated:
        return redirect(f"{settings.LOGIN_URL}?next={request.path}")
    if not perm.can_view_report(request.user, report):
        messages.error(request, "You don't have access to that report.")
        return redirect("mine")
    return render(request, "success.html", {"report": report})


@login_required
def mine(request):
    reports = (
        Report.objects.filter(citizen=request.user)
        .select_related("duplicate_of")
        .prefetch_related("votes", "comments")
        .order_by("-created_at")
    )
    completed_statuses = ("resolved", "confirmed")
    counts = reports.aggregate(
        total=Count("pk"),
        completed=Count("pk", filter=Q(status__in=completed_statuses)),
    )
    counts["open"] = counts["total"] - counts["completed"]
    selected_view = request.GET.get("view")
    if selected_view == "open":
        reports = reports.exclude(status__in=completed_statuses)
    elif selected_view == "completed":
        reports = reports.filter(status__in=completed_statuses)
    else:
        selected_view = "all"
    page = Paginator(reports, 20).get_page(request.GET.get("page"))
    return render(
        request, "mine.html", {"reports": page, "page_obj": page, "counts": counts, "selected_view": selected_view}
    )


def assign_reason(report):
    """Explain why the officer list is empty, or return None when it isn't.

    The dropdown filters on the report's state *and* department, so an admin
    can be left with no selectable officer even though staff exist in their
    state. Say exactly which filter is blocking instead of a generic hint.
    """
    if not report.state:
        return "This report has no state on record, so no officer can be selected."

    in_state = User.objects.filter(profile__role="officer", profile__state=report.state)
    total = in_state.count()
    if total == 0:
        return (
            f"No field officers are registered in {report.get_state_display()} yet, "
            "so this report can't be assigned. A super admin can create one from "
            "Staff accounts."
        )

    if report.department:
        matching = in_state.filter(
            Q(profile__department=report.department) | Q(profile__department="")
        ).count()
        if matching == 0:
            depts = sorted(
                set(in_state.exclude(profile__department="").values_list("profile__department", flat=True))
            )
            shown = ", ".join(depts[:3]) + ("…" if len(depts) > 3 else "")
            verb = "works" if total == 1 else "work"
            return (
                f"The {total} officer{'' if total == 1 else 's'} in "
                f"{report.get_state_display()} {verb} in other departments "
                f"({shown}), so none can take a {report.department} report. "
                "A super admin can add an officer for this department."
            )
    return None


@login_required
def profile(request):
    from .models import ChannelLink

    user_profile = get_profile(request.user)
    form = ProfileForm(request.POST or None, instance=user_profile)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Preferred language updated.")
        return redirect("profile")
    telegram_enabled = feature_enabled("CHANNELS")
    telegram_linked = bool(
        telegram_enabled and ChannelLink.objects.filter(user=request.user, channel="telegram").exists()
    )
    return render(
        request,
        "profile.html",
        {
            "form": form,
            "profile": user_profile,
            "telegram_enabled": telegram_enabled,
            "telegram_linked": telegram_linked,
        },
    )


@login_required
def connect_telegram(request):
    """Handle the 'Connect Telegram' button on the profile page.

    Creates a one-time linking code (rate limited to 5 per hour per user)
    and shows the Telegram start URL. POST-only with CSRF protection.
    """
    from django.contrib import messages
    from django.http import JsonResponse
    from django.shortcuts import redirect
    from django.utils import timezone

    from reports.models import ChannelLinkCode

    if not feature_enabled("CHANNELS"):
        raise Http404("Telegram linking is not enabled.")

    # Rate limiting: 5 per hour per user
    rate_key = f"telegram:connect_code:{request.user.id}"
    code_count = cache.get(rate_key, 0)
    if code_count >= 5:
        return JsonResponse(
            {"success": False, "error": "Too many connection attempts. Try again later."},
            status=429,
        )

    if request.method == "POST":
        # A link code grants account access, so it must come from a CSPRNG.
        import secrets
        import string

        alphabet = string.ascii_lowercase + string.digits
        code = "".join(secrets.choice(alphabet) for _ in range(8))
        expires_at = timezone.now() + timezone.timedelta(minutes=10)

        ChannelLinkCode.objects.filter(user=request.user, used=False).delete()
        ChannelLinkCode.objects.create(user=request.user, code=code, expires_at=expires_at)

        # Increment rate limit counter
        cache.set(rate_key, code_count + 1, 60 * 60)  # 1 hour

        # Build the Telegram start URL
        bot_username = getattr(settings, "TELEGRAM_BOT_USERNAME", "")

        if bot_username:
            start_url = f"https://t.me/{bot_username}?start={code}"
        else:
            start_url = f"https://t.me/civicconnect_bot?start={code}"

        # Return the URL (for AJAX use) or redirect
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return JsonResponse(
                {
                    "success": True,
                    "start_url": start_url,
                    "code": code,
                }
            )
        else:
            messages.success(
                request,
                f"A one-time code has been generated. Visit: {start_url}",
            )
            return redirect("profile")

    # GET request — just show the button page
    # Rate limit already checked above for non-POST
    return redirect("profile")


@login_required
def detail(request, pk):
    report = get_object_or_404(
        Report.objects.select_related("citizen", "assigned_to").prefetch_related(
            "comments__user", "timeline__actor", "votes"
        ),
        pk=pk,
    )
    if not perm.can_view_report(request.user, report):
        messages.error(request, "You don't have access to that report.")
        return redirect("mine")
    return render(request, "detail.html", _detail_context(request, report))


def _detail_context(request, report):
    profile = get_profile(request.user)
    prediction_enabled = feature_enabled("PREDICTION")
    repair_estimate = prediction.eta_days(report) if prediction_enabled else None
    status_labels = dict(Report.STATUS)
    transitions = [
        {"code": code, "label": status_labels.get(code, code.replace("_", " ").title())}
        for code in sorted(allowed_transitions(report, request.user, profile))
    ]
    translation_enabled = feature_enabled("TRANSLATION")
    is_staff = perm.is_staff_role(request.user)
    viewer_language = translate_ai.preferred_language(profile)
    report_language = translate_ai.report_language(report)
    comments_qs = report.comments.select_related("user", "user__profile").order_by("created_at")
    if not is_staff:
        comments_qs = comments_qs.filter(internal_only=False)
    comments = list(comments_qs)
    for comment in comments:
        comment.detected_lang = translate_ai.detect_language(comment.original_text)
        comment.source_lang_label = translate_ai.language_name(comment.detected_lang)
        comment.auto_translate = bool(
            translation_enabled and is_staff and comment.detected_lang != viewer_language
        )
        comment.show_stored_translation = bool(
            translation_enabled
            and not is_staff
            and comment.body_translated
            and comment.body_translated_lang == viewer_language
            and comment.body_translated != comment.original_text
        )
        author_profile = getattr(comment.user, "profile", None)
        author_is_staff = bool(author_profile and getattr(author_profile, "role", "citizen") != "citizen")
        comment.show_translate_button = bool(
            translation_enabled
            and not is_staff
            and not comment.internal_only
            and author_is_staff
            and not comment.show_stored_translation
            and comment.detected_lang != viewer_language
        )
    staff_translate_report = bool(translation_enabled and is_staff and report_language != viewer_language)
    latest_check = None
    if is_staff:
        latest_check = report.resolution_checks.order_by("-created_at", "-id").first()
    clustering_enabled = feature_enabled("CLUSTERING")
    cluster_info = None
    if clustering_enabled and report.cluster_id:
        # Only aggregate counts leave this block; never other members' titles
        # or ids, so a citizen response cannot leak another reporter's data.
        cluster_info = {
            "count": Report.objects.filter(cluster_id=report.cluster_id).count(),
            "combined_upvotes": Vote.objects.filter(report__cluster_id=report.cluster_id).count(),
        }
    officers = User.objects.none()
    assign_note = None
    if perm.can_assign(request.user, report):
        if report.state:
            officers = (
                User.objects.filter(
                    profile__role="officer",
                    profile__state=report.state,
                )
                .select_related("profile")
                .order_by("username")
            )
            if report.department:
                officers = officers.filter(
                    Q(profile__department=report.department) | Q(profile__department="")
                )
        if not officers.exists():
            assign_note = assign_reason(report)
    return {
        "report": report,
        "analysis": report.analyses.order_by("-created_at").first(),
        "latest_check": latest_check,
        "resolution_verify_enabled": resolution_verify.feature_enabled("RESOLUTION_VERIFY"),
        "copilot_enabled": feature_enabled("COPILOT"),
        "clustering_enabled": clustering_enabled,
        "cluster_info": cluster_info,
        "prediction_enabled": prediction_enabled,
        "repair_estimate": repair_estimate,
        "comments": comments,
        "profile": profile,
        "officers": officers,
        "assign_note": assign_note,
        "allowed_statuses": transitions,
        "can_assign": perm.can_assign(request.user, report),
        "can_change_status": perm.can_change_status(request.user, report),
        "can_handle_safety": feature_enabled("SAFETY_LANE") and perm.can_handle_safety(request.user, report),
        "safety_enabled": feature_enabled("SAFETY_LANE"),
        "has_voted": report.votes.filter(user=request.user).exists(),
        "translation_enabled": translation_enabled,
        "viewer_language": viewer_language,
        "report_language": report_language,
        "report_language_label": translate_ai.language_name(report_language),
        "citizen_language_label": translate_ai.language_name(translate_ai.preferred_language(report.citizen)),
        "staff_translate_report": staff_translate_report,
    }


@login_required
@require_GET
def report_summary(request, pk):
    report = get_object_or_404(Report, pk=pk)
    if not perm.can_view_report(request.user, report):
        return JsonResponse({"error": "You don't have access to that report."}, status=403)
    return JsonResponse(
        {
            "id": report.id,
            "title": report.title,
            "description": (report.description or "")[:220],
            "category": report.category,
            "category_display": report.get_category_display(),
            "status": report.status,
            "status_display": report.get_status_display(),
            "priority": report.priority,
            "priority_display": report.get_priority_display(),
            "priority_score": report.priority_score,
            "department": report.department or "",
            "state": report.state or "",
            "state_display": report.get_state_display() if report.state else "",
            "address": report.address or "",
            "image_url": report.image.url if report.image else "",
            "resolution_image_url": report.resolution_image.url if report.resolution_image else "",
            "created_at": report.created_at.strftime("%d %b %Y"),
            "upvotes": report.votes.count(),
            "rating": report.rating,
            "detail_url": reverse("detail", args=[report.id]),
        }
    )


@login_required
@require_POST
def add_comment(request, pk):
    report = get_object_or_404(Report, pk=pk)
    if not perm.can_comment(request.user, report):
        messages.error(request, "You can't comment on that report.")
        return redirect("mine")
    action = (request.POST.get("action") or "").strip()
    preview_requested = action == "preview"
    if not preview_requested and exceeded(
        f"comment:{request.user.id}",
        getattr(settings, "COMMENT_RATE_LIMIT", "20/hour"),
    ):
        messages.error(request, "You're commenting too quickly. Try again later.")
        return redirect("detail", pk=pk)
    text = (request.POST.get("text") or "").strip()
    if not text:
        if preview_requested and _wants_json(request):
            return JsonResponse({"success": False, "error": "Write a comment before previewing."}, status=400)
        messages.error(request, "Write a comment before posting.")
        return redirect("detail", pk=pk)
    if len(text) > 2000:
        if preview_requested and _wants_json(request):
            return JsonResponse(
                {"success": False, "error": "Comments are limited to 2,000 characters."},
                status=400,
            )
        messages.error(request, "Comments are limited to 2,000 characters.")
        return redirect("detail", pk=pk)
    if preview_requested:
        if not perm.is_staff_role(request.user) or not feature_enabled("TRANSLATION"):
            if _wants_json(request):
                return JsonResponse({"success": False, "error": "Translation is not available."}, status=404)
            messages.error(request, "Translation is not available.")
            return redirect("detail", pk=pk)
        if exceeded(
            f"translate:{request.user.id}",
            getattr(settings, "TRANSLATION_RATE_LIMIT", "60/hour"),
        ):
            if _wants_json(request):
                return JsonResponse(
                    {"success": False, "error": "Too many translation requests. Try again later."},
                    status=429,
                )
            messages.error(request, "Too many translation requests. Try again later.")
            return redirect("detail", pk=pk)
        if request.POST.get("internal_only") == "1":
            source = translate_ai.detect_language(text)
            target = translate_ai.preferred_language(report.citizen)
            preview = {
                "success": True,
                "original": text,
                "text": text,
                "translated": False,
                "fallback": False,
                "already_target": source == target,
                "notice": "",
                "source_lang": source,
                "source_label": translate_ai.language_name(source),
                "detected_lang": source,
                "target_lang": target,
                "target_label": translate_ai.language_name(target),
                "source": "original",
            }
        else:
            preview = _comment_translation_preview(report, text)
        if _wants_json(request):
            return JsonResponse(preview)
        context = _detail_context(request, report)
        context.update(
            {
                "translation_preview": preview,
                "preview_text": text,
                "preview_translate_checked": True,
            }
        )
        return render(request, "detail.html", context)
    internal = request.POST.get("internal_only") == "1" and perm.is_staff_role(request.user)
    comment_fields = {
        "report": report,
        "user": request.user,
        "text": text,
        "internal_only": internal,
    }
    translate_reply = (
        request.POST.get("translate_comment") == "1"
        and perm.is_staff_role(request.user)
        and feature_enabled("TRANSLATION")
        and not internal
    )
    if translate_reply:
        preview = _comment_translation_preview(report, text)
        comment_fields["body_original"] = text
        comment_fields["body_translated"] = preview.get("text") or text
        if preview.get("translated"):
            comment_fields["body_translated_lang"] = preview.get("target_lang") or ""
        if preview.get("fallback") or preview.get("notice"):
            messages.info(request, preview.get("notice") or translate_ai.NOT_AVAILABLE_NOTICE)
    Comment.objects.create(**comment_fields)
    _mark_copilot_draft_used(request, report)
    messages.success(request, "Comment posted.")
    return redirect("detail", pk=pk)


def _safe_translate(text, target_lang, source_lang=None):
    original = str(text or "")
    try:
        return translate_ai.translate(original, target_lang, source_lang=source_lang)
    except Exception:
        log.warning("Translation failed; returning original text")
        return {
            "text": original,
            "original": original,
            "detected_lang": translate_ai.detect_language(original),
            "source_lang": translate_ai.detect_language(original),
            "target_lang": target_lang,
            "translated": False,
            "already_target": False,
            "cached": False,
            "source": "fallback",
            "fallback": True,
            "notice": translate_ai.NOT_AVAILABLE_NOTICE,
        }


def _comment_translation_preview(report, text):
    target = translate_ai.preferred_language(report.citizen)
    source = translate_ai.detect_language(text)
    result = _safe_translate(text, target, source_lang=source)
    return {
        "success": True,
        "original": str(text or ""),
        "text": result.get("text") or str(text or ""),
        "translated": bool(result.get("translated")),
        "fallback": bool(result.get("fallback")),
        "already_target": bool(result.get("already_target")),
        "notice": result.get("notice") or "",
        "source_lang": result.get("source_lang") or source,
        "source_label": translate_ai.language_name(result.get("source_lang") or source),
        "detected_lang": result.get("detected_lang") or source,
        "target_lang": target,
        "target_label": translate_ai.language_name(target),
        "source": result.get("source") or "original",
    }


def _translation_field_payload(original, result, fallback_lang):
    return {
        "original": str(original or ""),
        "text": result.get("text") if result.get("text") is not None else str(original or ""),
        "translated": bool(result.get("translated")),
        "fallback": bool(result.get("fallback")),
        "already_target": bool(result.get("already_target")),
        "notice": result.get("notice") or "",
        "source_lang": result.get("source_lang") or fallback_lang,
        "target_lang": result.get("target_lang") or "",
        "detected_lang": result.get("detected_lang") or fallback_lang,
        "source": result.get("source") or "original",
    }


def _wants_json(request):
    accept = (request.headers.get("Accept") or "").lower()
    return (
        "application/json" in accept
        or request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or request.POST.get("format") == "json"
    )


def _translation_request_data(request):
    if request.content_type == "application/json":
        try:
            data = json.loads(request.body.decode("utf-8") or "{}")
        except (UnicodeDecodeError, ValueError, TypeError):
            return None
        return data if isinstance(data, dict) else None
    return {key: value for key, value in request.POST.items() if key not in ("csrfmiddlewaretoken",)}


def _positive_int(value):
    if isinstance(value, bool):
        return None
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _translation_error(message, status=400):
    return JsonResponse({"success": False, "error": message}, status=status)


@login_required
@require_POST
def translate_api(request):
    """Translate a report or comment for the signed-in viewer by object reference."""
    if not feature_enabled("TRANSLATION"):
        return _translation_error("Translation is not available.", status=404)
    data = _translation_request_data(request)
    if data is None:
        return _translation_error("Send JSON with report_id or comment_id.")
    keys = {str(key) for key in data if str(key) != "csrfmiddlewaretoken"}
    if "text" in keys or not keys.issubset({"report_id", "comment_id"}):
        return _translation_error("Only report_id or comment_id object references are accepted.")
    has_report = "report_id" in keys and str(data.get("report_id", "")).strip() != ""
    has_comment = "comment_id" in keys and str(data.get("comment_id", "")).strip() != ""
    if has_report == has_comment:
        return _translation_error("Provide exactly one of report_id or comment_id.")
    if has_report:
        object_id = _positive_int(data.get("report_id"))
        if object_id is None:
            return _translation_error("Provide a valid report_id.")
    else:
        object_id = _positive_int(data.get("comment_id"))
        if object_id is None:
            return _translation_error("Provide a valid comment_id.")
    profile = get_profile(request.user)
    is_staff = perm.is_staff_role(request.user)
    target_lang = translate_ai.preferred_language(profile)
    if has_report:
        report = Report.objects.select_related("citizen", "assigned_to").filter(pk=object_id).first()
        if report is None:
            return _translation_error("Report not found.", status=404)
        if not perm.can_view_report(request.user, report):
            if not is_staff:
                return _translation_error("You don't have access to that report.", status=403)
            return _translation_error("Report not found.", status=404)
        if exceeded(
            f"translate:{request.user.id}",
            getattr(settings, "TRANSLATION_RATE_LIMIT", "60/hour"),
        ):
            return _translation_error("Too many translation requests. Try again later.", status=429)
        source_lang = translate_ai.report_language(report)
        title_result = _safe_translate(report.title, target_lang, source_lang=source_lang)
        description_result = _safe_translate(report.description, target_lang, source_lang=source_lang)
        title_payload = _translation_field_payload(report.title, title_result, source_lang)
        description_payload = _translation_field_payload(report.description, description_result, source_lang)
        fields = {"title": title_payload, "description": description_payload}
        fields_with_results = [title_payload, description_payload]
        notice = next((item["notice"] for item in fields_with_results if item["notice"]), "")
        payload = {
            "success": True,
            "object": "report",
            "report_id": report.id,
            "source_lang": source_lang,
            "source_label": translate_ai.language_name(source_lang),
            "target_lang": target_lang,
            "target_label": translate_ai.language_name(target_lang),
            "detected_lang": source_lang,
            "translated": any(item["translated"] for item in fields_with_results),
            "fallback": any(item["fallback"] for item in fields_with_results),
            "notice": notice,
            "text": title_payload["text"],
            "title": title_payload["text"],
            "original_title": report.title,
            "description": description_payload["text"],
            "original_description": report.description,
            "original": {"title": report.title, "description": report.description},
            "fields": fields,
        }
        return JsonResponse(payload)
    comment = Comment.objects.select_related("report", "user").filter(pk=object_id).first()
    if comment is None:
        return _translation_error("Comment not found.", status=404)
    if comment.internal_only and not is_staff:
        return _translation_error("Comment not found.", status=404)
    if not perm.can_view_report(request.user, comment.report):
        if not is_staff:
            return _translation_error("You don't have access to that report.", status=403)
        return _translation_error("Comment not found.", status=404)
    if exceeded(
        f"translate:{request.user.id}",
        getattr(settings, "TRANSLATION_RATE_LIMIT", "60/hour"),
    ):
        return _translation_error("Too many translation requests. Try again later.", status=429)
    original = comment.original_text
    source_lang = translate_ai.detect_language(original)
    if comment.body_translated and comment.body_translated_lang == target_lang and source_lang != target_lang:
        result = {
            "text": comment.body_translated,
            "original": original,
            "detected_lang": source_lang,
            "source_lang": source_lang,
            "target_lang": target_lang,
            "translated": True,
            "already_target": False,
            "cached": True,
            "source": "stored",
            "fallback": False,
            "notice": "",
        }
    else:
        result = _safe_translate(original, target_lang, source_lang=source_lang)
    payload = {
        "success": True,
        "object": "comment",
        "comment_id": comment.id,
        "report_id": comment.report_id,
        "source_lang": result.get("source_lang") or source_lang,
        "source_label": translate_ai.language_name(result.get("source_lang") or source_lang),
        "target_lang": target_lang,
        "target_label": translate_ai.language_name(target_lang),
        "detected_lang": result.get("detected_lang") or source_lang,
        "text": result.get("text") or original,
        "original": result.get("original") if result.get("original") is not None else original,
        "translated": bool(result.get("translated")),
        "fallback": bool(result.get("fallback")),
        "already_target": bool(result.get("already_target")),
        "notice": result.get("notice") or "",
        "source": result.get("source") or "original",
    }
    return JsonResponse(payload)


@login_required
@require_POST
def vote_report(request, pk):
    report = get_object_or_404(Report, pk=pk)
    if not perm.can_vote(request.user, report):
        return redirect("detail", pk=pk)
    # Serialise toggles per report row so concurrent POSTs cannot insert two
    # votes or both think they removed an existing one.
    with transaction.atomic():
        Report.objects.select_for_update().only("id").get(pk=report.pk)
        deleted, _rows = Vote.objects.filter(report=report, user=request.user).delete()
        if not deleted:
            try:
                with transaction.atomic():
                    Vote.objects.create(report=report, user=request.user)
            except IntegrityError:
                pass
    return redirect("detail", pk=pk)


def notify_status_change(report):
    notifier.notify_status_change(report)


@login_required
@require_POST
def safety_ack(request, pk):
    report = get_object_or_404(Report, pk=pk)
    if not feature_enabled("SAFETY_LANE"):
        return HttpResponse(status=404)
    if not perm.can_handle_safety(request.user, report):
        return HttpResponseForbidden("You don't have permission to acknowledge this report.")
    if exceeded(
        f"safety_ack:{request.user.id}",
        getattr(settings, "SAFETY_ACK_RATE_LIMIT", "60/hour"),
    ):
        messages.error(request, "You're sending too many acknowledgements. Try again later.")
        return _redirect_after_action(request, report)
    if not report.safety_critical:
        messages.error(request, "This report is not flagged safety-critical.")
        return _redirect_after_action(request, report)
    with transaction.atomic():
        locked = Report.objects.select_for_update().get(pk=report.pk)
        if locked.safety_ack_at is None:
            locked.safety_ack_at = timezone.now()
            locked.safety_ack_by = request.user
            locked.save(update_fields=["safety_ack_at", "safety_ack_by", "updated_at"])
            messages.success(request, "Safety alert acknowledged.")
        else:
            messages.info(request, "This safety alert was already acknowledged.")
    return _redirect_after_action(request, report)


@login_required
@require_POST
def safety_downgrade(request, pk):
    report = get_object_or_404(Report, pk=pk)
    if not feature_enabled("SAFETY_LANE"):
        return HttpResponse(status=404)
    if not perm.can_handle_safety(request.user, report):
        return HttpResponseForbidden("You don't have permission to downgrade this report.")
    if exceeded(
        f"safety_downgrade:{request.user.id}",
        getattr(settings, "SAFETY_DOWNGRADE_RATE_LIMIT", "30/hour"),
    ):
        messages.error(request, "You're sending too many requests. Try again later.")
        return _redirect_after_action(request, report)
    reason = (request.POST.get("reason") or "").strip()[:200]
    if not reason:
        messages.error(request, "A reason is required to downgrade a safety-critical report.")
        return _redirect_after_action(request, report)
    with transaction.atomic():
        locked = Report.objects.select_for_update().get(pk=report.pk)
        if not locked.safety_critical:
            messages.info(request, "This report is not flagged safety-critical.")
            return _redirect_after_action(request, report)
        old_status = locked.status
        locked.safety_critical = False
        locked.save(update_fields=["safety_critical", "updated_at"])
        StatusEvent.objects.create(
            report=locked,
            old_status=old_status,
            new_status=old_status,
            actor=request.user,
            note=f"Safety-critical downgraded: {reason}"[:255],
        )
    messages.success(request, "Safety-critical flag cleared and the reason was recorded.")
    return _redirect_after_action(request, report)


@login_required
@require_POST
def update_status(request, pk):
    report = get_object_or_404(Report, pk=pk)
    profile = get_profile(request.user)
    if not perm.can_change_status(request.user, report):
        messages.error(request, "You don't have permission to update that report.")
        return _redirect_after_action(request, report)
    new_status = request.POST.get("status", "")
    cleaned, gps_hint, upload_error = validate_and_clean_image(request.FILES.get("resolution_photo"))
    if upload_error:
        messages.error(request, upload_error)
        return _redirect_after_action(request, report)
    try:
        with transaction.atomic():
            transition_report(report, new_status, request.user, profile, request.POST.get("note", ""))
            if cleaned:
                _save_resolution_photo(report, cleaned, gps_hint)
    except InvalidTransition as exc:
        messages.error(request, str(exc))
        return _redirect_after_action(request, report)
    _mark_copilot_draft_used(request, report)
    notify_status_change(report)
    messages.success(request, f"Report #{report.id} is now {report.get_status_display()}.")
    return _redirect_after_action(request, report)


def _save_resolution_photo(report, cleaned, gps_hint):
    """Store an after photo with EXIF GPS extracted, without replacing others."""
    old_name = report.resolution_image.name if report.resolution_image else ""
    report.resolution_image.save(cleaned.name, cleaned, save=False)
    report.resolution_lat, report.resolution_lng = gps_hint if gps_hint else (None, None)
    report.save(
        update_fields=[
            "resolution_image",
            "resolution_lat",
            "resolution_lng",
            "updated_at",
        ]
    )
    if old_name and old_name != report.resolution_image.name:
        try:
            report._meta.get_field("resolution_image").storage.delete(old_name)
        except Exception:
            log.warning("Could not remove replaced resolution upload")


@login_required
@require_POST
def upload_resolution_photo(request, pk):
    report = get_object_or_404(Report, pk=pk)
    if not perm.can_change_status(request.user, report):
        return HttpResponseForbidden("You don't have permission to update that report.")
    if exceeded(
        f"resolution-upload:{request.user.id}",
        getattr(settings, "RESOLUTION_UPLOAD_RATE_LIMIT", "20/hour"),
    ):
        messages.error(request, "You're uploading photos too quickly. Try again later.")
        return redirect("detail", pk=pk)
    cleaned, gps_hint, upload_error = validate_and_clean_image(request.FILES.get("resolution_photo"))
    if upload_error:
        messages.error(request, upload_error)
        return redirect("detail", pk=pk)
    if not cleaned:
        messages.error(request, "Choose an after photo to upload.")
        return redirect("detail", pk=pk)
    if not report.image:
        messages.error(request, "This report has no original photo to compare against.")
        return redirect("detail", pk=pk)
    with transaction.atomic():
        locked = Report.objects.select_for_update().get(pk=report.pk)
        _save_resolution_photo(locked, cleaned, gps_hint)
        StatusEvent.objects.create(
            report=locked,
            old_status=locked.status,
            new_status=locked.status,
            actor=request.user,
            note="Resolution photo uploaded by staff",
        )
        if locked.status == "resolved":
            report_pk = locked.pk
            transaction.on_commit(lambda: resolution_verify.schedule_resolution_check(report_pk))
    messages.success(request, "Resolution photo saved.")
    return redirect("detail", pk=pk)


@login_required
@require_POST
def rerun_resolution_check(request, pk):
    report = get_object_or_404(Report, pk=pk)
    if not perm.is_staff_role(request.user) or not perm.can_view_report(request.user, report):
        return HttpResponseForbidden("You don't have permission to re-run that check.")
    if not resolution_verify.feature_enabled("RESOLUTION_VERIFY"):
        messages.error(request, "Resolution verification is currently disabled.")
        return redirect("detail", pk=pk)
    if exceeded(
        f"resolution-recheck:{request.user.id}",
        getattr(settings, "RESOLUTION_RECHECK_RATE_LIMIT", "10/hour"),
    ):
        messages.error(request, "You're re-running checks too quickly. Try again later.")
        return redirect("detail", pk=pk)
    if report.status not in ("resolved", "confirmed"):
        messages.error(request, "Resolution checks only run on resolved reports.")
        return redirect("detail", pk=pk)
    if not report.image or not report.resolution_image:
        messages.error(request, "Add both the original and after photos before re-running the check.")
        return redirect("detail", pk=pk)
    with transaction.atomic():
        StatusEvent.objects.create(
            report=report,
            old_status=report.status,
            new_status=report.status,
            actor=request.user,
            note="Resolution check re-run requested by staff",
        )
        report_pk = report.pk
        transaction.on_commit(lambda: resolution_verify.schedule_resolution_check(report_pk))
    messages.success(request, "Resolution check queued.")
    return redirect("detail", pk=pk)


def _redirect_after_action(request, report):
    next_url = request.POST.get("next") or request.GET.get("next")
    if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
        return redirect(next_url)
    if perm.is_staff_role(request.user):
        return redirect("dashboard")
    return redirect("detail", pk=report.pk)


def _apply_common_filters(qs, request):
    category = request.GET.get("category")
    status = request.GET.get("status")
    priority = request.GET.get("priority")
    query = (request.GET.get("q") or "").strip()[:100]
    state = request.GET.get("state")
    if category in dict(Report.CATEGORIES):
        qs = qs.filter(category=category)
    if status in dict(Report.STATUS):
        qs = qs.filter(status=status)
    if priority in dict(Report.PRIORITY):
        qs = qs.filter(priority=priority)
    if query:
        qs = qs.filter(
            Q(title__icontains=query) | Q(description__icontains=query) | Q(address__icontains=query)
        )
    if state in dict(STATES):
        qs = qs.filter(state=state)
    if request.GET.get("verification") == "unverified":
        qs = (
            qs.filter(status__in=("resolved", "confirmed"))
            .alias(_latest_verdict=resolution_verify.latest_verdict_subquery())
            .filter(_latest_verdict="suspicious")
        )
    if request.GET.get("safety") == "critical":
        qs = qs.filter(safety_critical=True)
    return qs


def _queue_attention_filters(now):
    return {
        "overdue": Q(sla_due__lt=now) & ~Q(status__in=("resolved", "confirmed")),
        "review": Q(needs_review=True),
        "escalated": Q(
            priority__in=("high", "critical"),
            status__in=("reported", "acknowledged"),
            created_at__lt=now - timedelta(hours=ESCALATION_HOURS),
        ),
    }


def _filtered_staff_queue(request, profile):
    qs = _apply_common_filters(perm.staff_scope(profile), request)
    attention = _queue_attention_filters(timezone.now()).get(request.GET.get("attention"))
    return qs.filter(attention) if attention is not None else qs


@login_required
def dashboard(request):
    profile = get_profile(request.user)
    if profile.role == "citizen":
        return redirect("mine")
    qs = _apply_common_filters(perm.staff_scope(profile), request)
    safety_enabled = feature_enabled("SAFETY_LANE")
    safety_unacked_count = 0
    if safety_enabled:
        safety_unacked_count = (
            perm.staff_scope(profile)
            .filter(safety_critical=True, safety_ack_at__isnull=True)
            .exclude(status__in=("resolved", "confirmed"))
            .count()
        )
    risk_enabled = feature_enabled("PREDICTION")
    risk_filter = risk_enabled and request.GET.get("risk") == "high"
    risk_tables = prediction.PredictionTables.load() if risk_enabled else None
    attention_filters = _queue_attention_filters(timezone.now())
    selected_attention = request.GET.get("attention")
    if selected_attention not in attention_filters:
        selected_attention = ""
    attention_counts = qs.aggregate(
        **{name: Count("id", filter=condition) for name, condition in attention_filters.items()}
    )
    if selected_attention:
        qs = qs.filter(attention_filters[selected_attention])
    counts = qs.aggregate(
        total=Count("id"),
        reported=Count("id", filter=Q(status="reported")),
        progress=Count("id", filter=Q(status="progress")),
        resolved=Count("id", filter=Q(status__in=("resolved", "confirmed"))),
        review=Count("id", filter=attention_filters["review"]),
        overdue=Count("id", filter=attention_filters["overdue"]),
    )
    page_qs = (
        qs.select_related("citizen", "assigned_to", "duplicate_of")
        .prefetch_related("votes")
        .annotate(vote_count=Count("votes", distinct=True))
        .order_by("-created_at")
    )
    if risk_filter:
        filtered = []
        for report in page_qs:
            report.sla_risk = prediction.breach_risk(report, tables=risk_tables)
            if prediction.is_high_risk(report.sla_risk):
                filtered.append(report)
        page = Paginator(filtered, 25).get_page(request.GET.get("page"))
    else:
        page = Paginator(page_qs, 25).get_page(request.GET.get("page"))
    if risk_enabled:
        for report in page:
            if not hasattr(report, "sla_risk"):
                report.sla_risk = prediction.breach_risk(report, tables=risk_tables)
    clustering_enabled = feature_enabled("CLUSTERING")
    groups = clustering.dashboard_groups(profile) if clustering_enabled else []
    page_ids = [report.pk for report in page]
    latest_verdicts = {}
    if page_ids:
        from .models import ResolutionCheck

        for report_id, verdict in (
            ResolutionCheck.objects.filter(report_id__in=page_ids)
            .order_by("report_id", "-created_at", "-id")
            .values_list("report_id", "verdict")
        ):
            latest_verdicts.setdefault(report_id, verdict)
    for report in page:
        report.latest_verdict = latest_verdicts.get(report.pk, "")
    return render(
        request,
        "dashboard.html",
        {
            "reports": page,
            "page_obj": page,
            "categories": Report.CATEGORIES,
            "states": STATES,
            "statuses": Report.STATUS,
            "profile": profile,
            "escalation_hours": ESCALATION_HOURS,
            "attention_counts": attention_counts,
            "selected_attention": selected_attention,
            "risk_enabled": risk_enabled,
            "risk_filter": risk_filter,
            "safety_enabled": safety_enabled,
            "safety_unacked_count": safety_unacked_count,
            "briefing": _daily_briefing(qs),
            "clustering_enabled": clustering_enabled,
            "groups": groups,
            "stats": {
                "total": counts["total"],
                "reported": counts["reported"],
                "progress": counts["progress"],
                "resolved": counts["resolved"],
                "overdue": counts["overdue"],
                "review": counts["review"],
            },
        },
    )


def _report_geo_payload(qs):
    return public.map_points(qs)


@login_required
@require_GET
def dashboard_map_data(request):
    profile = get_profile(request.user)
    if profile.role == "citizen":
        return JsonResponse({"reports": []}, status=403)
    qs = _filtered_staff_queue(request, profile)
    return JsonResponse({"reports": _report_geo_payload(qs)})


@require_GET
def civic_pulse(request):
    filters = public.clean_public_filters(request.GET)
    reports = public.apply_public_filters(public.public_reports(), **filters)
    metrics = public.public_dashboard_metrics(reports, **filters)
    analyst_enabled = feature_enabled("ANALYST")
    latest_briefing = PublicBriefing.objects.order_by("-week_start").first() if analyst_enabled else None
    return render(
        request,
        "transparency.html",
        {
            "summary": metrics["summary"],
            "trend": metrics["trend"],
            "categories_breakdown": metrics["categories"],
            "statuses_breakdown": metrics["statuses"],
            "points": public.map_points(reports),
            "report_page": public.public_report_page(reports, request.GET.get("page")),
            "filters": filters,
            "states": STATES,
            "categories": Report.CATEGORIES,
            "statuses": Report.STATUS,
            "periods": public.PUBLIC_PERIODS.items(),
            "analyst_enabled": analyst_enabled,
            "safety_enabled": feature_enabled("SAFETY_LANE"),
            "clustering_enabled": feature_enabled("CLUSTERING"),
            "equity_enabled": feature_enabled("EQUITY"),
            "latest_briefing": latest_briefing,
        },
    )


@require_GET
def equity_transparency(request):
    if not feature_enabled("EQUITY"):
        raise Http404("Equity audit is not enabled.")
    snapshots = equity.latest_snapshots()
    states, cells = equity.public_rows(snapshots)
    summary = equity.summary_for(snapshots)
    return render(
        request,
        "equity.html",
        {
            "states": states,
            "cells": cells,
            "summary": summary,
            "explanation": equity.EXPLANATION,
            "minimum_reports": equity.MIN_AREA_REPORTS,
            "window_months": equity.WINDOW_MONTHS,
            "computed_at": snapshots[0].computed_at if snapshots else None,
        },
    )


@require_POST
def analyst_api(request):
    if not feature_enabled("ANALYST"):
        return JsonResponse({"success": False, "error": "Civic Pulse analyst is not available."}, status=404)
    ip = client_ip(request)
    rate_limited = exceeded(
        f"analyst:minute:{ip}",
        getattr(settings, "ANALYST_RATE_LIMIT", "6/minute"),
    )
    if not rate_limited:
        rate_limited = exceeded(
            f"analyst:day:{ip}",
            getattr(settings, "ANALYST_DAILY_RATE_LIMIT", "60/day"),
        )
    if rate_limited:
        return JsonResponse({"success": False, "error": "Too many questions. Try again later."}, status=429)
    question = (request.POST.get("question") or "").strip()
    if not question:
        return JsonResponse(
            {"success": False, "error": "Type a question about public report data."}, status=400
        )
    if len(question) > analyst_ai.MAX_QUESTION_CHARS:
        return JsonResponse(
            {
                "success": False,
                "error": f"Keep the question under {analyst_ai.MAX_QUESTION_CHARS} characters.",
            },
            status=400,
        )
    try:
        payload = analyst_ai.answer_question(question)
    except Exception:
        log.warning("analyst request failed; returning safe fallback")
        return JsonResponse(
            {
                "success": False,
                "supported": False,
                "error": "Could not answer that question right now. Please try again.",
                "source": "rules",
                "note": analyst_ai.NOTE,
            }
        )
    return JsonResponse(payload)


@require_GET
def public_map_data(request):
    filters = public.clean_public_filters(request.GET)
    reports = public.apply_public_filters(public.public_reports(), **filters)
    metrics = public.public_dashboard_metrics(reports, **filters)
    return JsonResponse(
        {
            "reports": public.map_points(reports),
            "summary": metrics["summary"],
            "filters": filters,
        }
    )


@require_GET
def public_report_preview(request, pk):
    report = get_object_or_404(public.public_reports(), pk=pk)
    return JsonResponse(public.public_report_preview(report))


@login_required
def analytics(request):
    profile = get_profile(request.user)
    if profile.role == "citizen":
        return redirect("mine")
    qs = perm.staff_scope(profile)
    category_labels = dict(Report.CATEGORIES)
    status_labels = dict(Report.STATUS)
    by_category = [
        {
            "key": row["category"],
            "label": category_labels.get(row["category"], row["category"]),
            "count": row["count"],
        }
        for row in qs.values("category").annotate(count=Count("id")).order_by("-count", "category")
    ]
    by_status = [
        {
            "key": row["status"],
            "label": status_labels.get(row["status"], row["status"]),
            "count": row["count"],
        }
        for row in qs.values("status").annotate(count=Count("id")).order_by("-count", "status")
    ]
    by_state = []
    if profile.role == "superadmin":
        state_labels = dict(STATES)
        state_counts = {}
        for row in qs.values("state").annotate(count=Count("id")).order_by():
            state = "TG" if row["state"] == "TS" else row["state"]
            state_counts[state] = state_counts.get(state, 0) + row["count"]
        by_state = [
            {"key": state, "label": state_labels.get(state, state or "Not recorded"), "count": count}
            for state, count in state_counts.items()
        ]
        by_state.sort(key=lambda row: (-row["count"], row["label"]))
    total = sum(row["count"] for row in by_category)
    resolved_qs = qs.filter(status__in=("resolved", "confirmed"), resolved_at__isnull=False)
    avg_resolution = resolved_qs.annotate(
        duration=ExpressionWrapper(F("resolved_at") - F("created_at"), output_field=DurationField())
    ).aggregate(avg=Avg("duration"))["avg"]
    today = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    since = today - timedelta(days=29)
    daily_counts = dict(
        qs.filter(created_at__gte=since, created_at__lt=today + timedelta(days=1))
        .annotate(day=TruncDate("created_at"))
        .values("day")
        .annotate(count=Count("id"))
        .values_list("day", "count")
    )
    trend = []
    if daily_counts:
        for offset in range(30):
            day = (since + timedelta(days=offset)).date()
            trend.append({"day": day, "count": daily_counts.get(day, 0)})
    return render(
        request,
        "analytics.html",
        {
            "profile": profile,
            "total": total,
            "by_category": by_category,
            "by_status": by_status,
            "by_state": by_state,
            "avg_resolution_hours": (
                round(avg_resolution.total_seconds() / 3600, 1) if avg_resolution is not None else None
            ),
            "trend": trend,
            "trend_peak": max(daily_counts.values(), default=0),
        },
    )


@login_required
def manage_admins(request):
    profile = get_profile(request.user)
    if profile.role != "superadmin":
        return redirect("dashboard")
    form = CreateAdminForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            user = form.save(commit=False)
            role = form.cleaned_data["role"]
            user.is_staff = True
            user.is_superuser = role == "superadmin"
            user.save()
            Profile.objects.update_or_create(
                user=user,
                defaults={
                    "role": role,
                    "state": form.cleaned_data.get("state", "") if role in ("admin", "officer") else "",
                    "department": form.cleaned_data.get("department", "") if role == "officer" else "",
                    "phone": form.cleaned_data.get("phone", ""),
                    "sms_opt_in": bool(form.cleaned_data.get("sms_opt_in")),
                },
            )
        role_label = dict(CreateAdminForm.base_fields["role"].choices).get(role, role)
        messages.success(request, f"{user.username} was added as {role_label}.")
        return redirect("manage_admins")
    admins = (
        Profile.objects.filter(role__in=["admin", "officer", "superadmin"])
        .select_related("user")
        .order_by("role", "state", "user__username")
    )
    return render(request, "manage_admins.html", {"form": form, "admins": admins, "profile": profile})


@login_required
def edit_admin(request, user_id):
    profile = get_profile(request.user)
    if profile.role != "superadmin":
        return redirect("dashboard")
    target = get_object_or_404(User, pk=user_id)
    target_profile = get_profile(target)
    if target == request.user:
        messages.error(request, "You can't edit your own staff profile.")
        return redirect("manage_admins")
    form = EditAdminForm(request.POST or None)
    # Pre-populate the form with the target's current profile data
    if request.method == "GET":
        form.fields["role"].initial = target_profile.role
        form.fields["state"].initial = (
            target_profile.state if target_profile.role in ("admin", "officer") else ""
        )
        form.fields["department"].initial = (
            target_profile.department if target_profile.role == "officer" else ""
        )
        form.fields["phone"].initial = target_profile.phone
        form.fields["sms_opt_in"].initial = target_profile.sms_opt_in

    if request.method == "POST" and form.is_valid():
        role = form.cleaned_data["role"]
        with transaction.atomic():
            target.is_staff = True
            target.is_superuser = role == "superadmin"
            target.save(update_fields=["is_staff", "is_superuser"])
            target_profile.role = role
            target_profile.state = form.cleaned_data.get("state", "") if role in ("admin", "officer") else ""
            target_profile.department = form.cleaned_data.get("department", "") if role == "officer" else ""
            target_profile.phone = form.cleaned_data.get("phone", "")
            target_profile.sms_opt_in = bool(form.cleaned_data.get("sms_opt_in"))
            target_profile.save(update_fields=["role", "state", "department", "phone", "sms_opt_in"])
        role_label = dict(EditAdminForm.base_fields["role"].choices).get(role, role)
        messages.success(request, f"{target.username} updated as {role_label}.")
        return redirect("manage_admins")

    return render(
        request,
        "edit_admin.html",
        {"form": form, "target": target, "target_profile": target_profile, "profile": profile},
    )


@login_required
@require_POST
def demote_admin(request, user_id):
    profile = get_profile(request.user)
    if profile.role != "superadmin":
        messages.error(request, "Only a super admin can change staff roles.")
        return redirect("dashboard")
    target = get_object_or_404(User, pk=user_id)
    if target == request.user:
        messages.error(request, "You can't remove your own admin access.")
        return redirect("manage_admins")
    with transaction.atomic():
        target_profile = get_profile(target)
        target_profile.role = "citizen"
        target_profile.state = ""
        target_profile.department = ""
        target_profile.save(update_fields=["role", "state", "department"])
        target.is_staff = False
        target.is_superuser = False
        target.save(update_fields=["is_staff", "is_superuser"])
    messages.success(request, f"{target.username} is now a resident account.")
    return redirect("manage_admins")


@login_required
def edit_report(request, pk):
    report = get_object_or_404(Report, pk=pk)
    if report.citizen != request.user:
        messages.error(request, "You can only edit your own reports.")
        return redirect("mine")
    if report.status != "reported":
        messages.error(request, "This report can no longer be edited because staff have started work.")
        return redirect("detail", pk=pk)
    uploads = _collect_uploaded_images(request)
    form = ReportForm(
        request.POST or None,
        request.FILES or None,
        instance=report,
        uploads=uploads,
    )
    if request.method == "POST" and form.is_valid():
        old_files = {
            report.image.name if report.image else "",
            report.image_thumb.name if report.image_thumb else "",
            report.resolution_image.name if report.resolution_image else "",
            report.public_image.name if report.public_image else "",
        }
        form_image = form.cleaned_data.get("image")
        if not uploads and form_image:
            uploads = [form_image]
        cleaned_list, gps_hint, upload_error = _clean_uploads(uploads)
        if upload_error:
            form.add_error("image", upload_error)
            return render(
                request,
                "form.html",
                _form_context(form, editing=True, report=report),
            )
        updated = form.save(commit=False)
        other_issue = form.cleaned_data.get("other_issue", "").strip()
        if other_issue:
            updated.description = (
                f"{updated.description}\n\nAdditional detail: {other_issue}".strip()
                if updated.description
                else other_issue
            )
        if gps_hint and not updated.latitude:
            updated.latitude, updated.longitude = gps_hint
        try:
            updated.latitude, updated.longitude = parse_coordinates(updated.latitude, updated.longitude)
        except LocationRequired as exc:
            form.add_error("latitude", str(exc))
            return render(
                request,
                "form.html",
                _form_context(form, editing=True, report=report),
            )
        if cleaned_list:
            check_error, _retry = _check_images_for_submission(
                cleaned_list, updated.title, updated.description, updated.category
            )
            if check_error:
                form.add_error("image", check_error)
                return render(
                    request,
                    "form.html",
                    _form_context(form, editing=True, report=report),
                )
            updated.image.save(cleaned_list[0].name, cleaned_list[0], save=False)
            updated.public_image = None
            updated.public_image_status = "pending"
            updated.blur_count = 0
        first_bytes, first_mime = _read_upload(cleaned_list[0]) if cleaned_list else (None, None)
        analysis = _run_analysis_and_apply(updated, first_bytes, first_mime, exclude_pk=updated.pk)
        with transaction.atomic():
            safety_changed = safety.apply_safety(updated, (analysis or {}).get("hazards", []))
            updated.save()
            services.record_analysis(updated, analysis)
            if safety_changed:
                safety.schedule_notify(updated.pk)
        if cleaned_list:
            # Replace thumbnail only after the new image is stored; remove
            # fresh files, not the previous image that was already deleted.
            _save_thumbnail(updated, overwrite=True)
            _save_extra_photos(updated, cleaned_list[1:], replace=True)
        new_files = {
            updated.image.name if updated.image else "",
            updated.image_thumb.name if updated.image_thumb else "",
            updated.resolution_image.name if updated.resolution_image else "",
            updated.public_image.name if updated.public_image else "",
        }
        for old_name in old_files:
            if old_name and old_name not in new_files:
                try:
                    updated.image.storage.delete(old_name)
                except Exception:
                    log.warning("Could not remove replaced upload %s", old_name)
        if cleaned_list:
            privacy_blur.schedule_public_image(updated.pk)
        messages.success(request, "Your report was updated.")
        return redirect("detail", pk=pk)
    return render(
        request,
        "form.html",
        _form_context(form, editing=True, report=report),
    )


@login_required
@require_POST
def withhold_public_photo(request, pk):
    report = get_object_or_404(Report, pk=pk)
    if not perm.is_staff_role(request.user) or not perm.can_view_report(request.user, report):
        return HttpResponseForbidden("You don't have permission to withhold that photo.")
    old_name = ""
    storage = report._meta.get_field("public_image").storage
    with transaction.atomic():
        locked = Report.objects.select_for_update().get(pk=report.pk)
        old_name = locked.public_image.name if locked.public_image else ""
        locked.public_image = None
        locked.public_image_status = "withheld"
        locked.save(update_fields=["public_image", "public_image_status", "updated_at"])
        StatusEvent.objects.create(
            report=locked,
            old_status=locked.status,
            new_status=locked.status,
            actor=request.user,
            note="Public photo withheld by staff",
        )
    if old_name:
        delete_stored_file_name(storage, old_name)
    messages.success(request, "The public photo was withheld. The public page shows a category icon.")
    return redirect("detail", pk=pk)


@login_required
def delete_report(request, pk):
    report = get_object_or_404(Report, pk=pk)
    if report.citizen != request.user:
        messages.error(request, "You can only delete your own reports.")
        return redirect("mine")
    if report.status != "reported":
        messages.error(request, "This report can no longer be deleted because staff have started work.")
        return redirect("detail", pk=pk)
    if request.method != "POST":
        return render(request, "confirm_delete.html", {"report": report})
    report.delete()
    messages.success(request, "Your report was deleted.")
    return redirect("mine")


@login_required
@require_GET
def get_address(request):
    latitude = request.GET.get("lat")
    longitude = request.GET.get("lon")
    try:
        lat, lon = float(latitude), float(longitude)
    except (TypeError, ValueError):
        return JsonResponse({"success": False, "error": "Location coordinates are missing."}, status=400)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return JsonResponse({"success": False, "error": "Location coordinates are invalid."}, status=400)
    if exceeded(
        f"geo:{client_ip(request)}",
        getattr(settings, "GEOCODE_RATE_LIMIT", "30/hour"),
    ):
        return JsonResponse(
            {"success": False, "error": "Too many address lookups. Try again later."}, status=429
        )
    payload, status_code = geocode.reverse_geocode(lat, lon)
    return JsonResponse(payload, status=status_code)


@require_POST
def quick_draft_api(request):
    if not request.user.is_authenticated:
        return JsonResponse({"success": False, "error": "Sign in to create a quick draft."}, status=401)
    if not feature_enabled("QUICK_REPORT"):
        return JsonResponse({"success": False, "error": "Quick draft is not available."}, status=404)
    if exceeded(
        f"quick-draft:{request.user.id}",
        getattr(settings, "QUICK_DRAFT_RATE_LIMIT", "10/hour"),
    ):
        return JsonResponse(
            {"success": False, "error": "Too many quick drafts. Try again later."}, status=429
        )

    transcript = (request.POST.get("transcript") or "").strip()
    if len(transcript) > quick_draft_ai.MAX_TRANSCRIPT_CHARS:
        return JsonResponse(
            {
                "success": False,
                "error": f"Keep the text under {quick_draft_ai.MAX_TRANSCRIPT_CHARS} characters.",
            },
            status=400,
        )
    raw_lat = (request.POST.get("lat") or "").strip()
    raw_lng = (request.POST.get("lng") or "").strip()
    pin_lat = pin_lng = None
    if raw_lat or raw_lng:
        if not (raw_lat and raw_lng):
            return JsonResponse(
                {"success": False, "error": "Provide both latitude and longitude."}, status=400
            )
        try:
            pin_lat, pin_lng = float(raw_lat), float(raw_lng)
        except (TypeError, ValueError):
            return JsonResponse({"success": False, "error": "Location coordinates are invalid."}, status=400)
        if not (-90 <= pin_lat <= 90 and -180 <= pin_lng <= 180):
            return JsonResponse({"success": False, "error": "Location coordinates are invalid."}, status=400)

    uploads = []
    seen = set()
    for key in ("image", "photo", "images", "photos"):
        for upload in request.FILES.getlist(key):
            marker = id(upload)
            if marker not in seen:
                seen.add(marker)
                uploads.append(upload)
    if not transcript and not uploads:
        return JsonResponse(
            {"success": False, "error": "Add a photo or a short voice note first."}, status=400
        )
    image_bytes_list = []
    gps_hint = None
    for upload in uploads:
        cleaned, hint, upload_error = validate_and_clean_image(upload)
        if upload_error:
            return JsonResponse({"success": False, "error": upload_error}, status=400)
        if cleaned is None:
            return JsonResponse({"success": False, "error": "That file is not a valid image."}, status=400)
        if hint and gps_hint is None:
            gps_hint = hint
        cleaned.seek(0)
        image_bytes_list.append(cleaned.read())

    latitude = longitude = None
    if pin_lat is not None:
        latitude, longitude, source = pin_lat, pin_lng, "pin"
    elif gps_hint:
        latitude, longitude = gps_hint
        source = "exif"
    else:
        source = "none"

    address = ""
    state = ""
    if latitude is not None and longitude is not None:
        geo, _status = geocode.reverse_geocode(latitude, longitude)
        if geo.get("success"):
            address = str(geo.get("address") or "")[:255]
            state = str(geo.get("state") or "")[:30]

    result = quick_draft_ai.generate_quick_draft(
        transcript=transcript,
        image_bytes_list=image_bytes_list or None,
        lang=request.POST.get("lang") or "",
    )
    draft = result["draft"]
    image_ok = result.get("image_check") in (None, "match", "none")
    duplicates = quick_draft_ai.duplicate_hints(draft, latitude, longitude) if image_ok else []
    return JsonResponse(
        {
            "success": True,
            "draft": draft,
            "location": {
                "lat": round(latitude, 7) if latitude is not None else None,
                "lng": round(longitude, 7) if longitude is not None else None,
                "address": address,
                "state": state,
                "source": source,
            },
            "duplicates": duplicates,
            "ai_source": result["ai_source"],
            "message": result["message"],
            "image_check": result.get("image_check", "none"),
            "retry": bool(result.get("retry")),
            "failed_index": result.get("failed_index"),
            "photo_results": result.get("photo_results", []),
            "photo_location_hints": result.get("photo_location_hints", []),
        }
    )


def _mark_copilot_draft_used(request, report):
    """Best-effort: mark a copilot draft used when its text form is submitted."""
    raw_id = (request.POST.get("copilot_draft_id") or "").strip()
    if not raw_id.isdigit():
        return
    try:
        with transaction.atomic():
            draft = (
                CopilotDraft.objects.select_for_update()
                .filter(
                    pk=int(raw_id),
                    report=report,
                    created_by=request.user,
                    used=False,
                )
                .first()
            )
            if draft:
                draft.used = True
                draft.save(update_fields=["used"])
    except Exception:
        log.warning("Could not mark copilot draft as used")


def _copilot_draft_response(request, report_id, kind):
    if not feature_enabled("COPILOT"):
        return JsonResponse({"success": False, "error": "Copilot is not available."}, status=404)
    if not perm.is_staff_role(request.user):
        return JsonResponse({"success": False, "error": "Copilot is for staff only."}, status=403)
    report = Report.objects.filter(pk=report_id).first()
    if report is None or not perm.can_view_report(request.user, report):
        return JsonResponse({"success": False, "error": "Report not found."}, status=404)
    if exceeded(
        f"copilot:{request.user.id}",
        getattr(settings, "COPILOT_RATE_LIMIT", "20/hour"),
    ):
        return JsonResponse(
            {"success": False, "error": "Too many copilot drafts. Try again later."},
            status=429,
        )
    result = copilot_ai.generate_draft(report, kind)
    draft = CopilotDraft.objects.create(
        report=report,
        kind=kind,
        text=result["text"],
        source=result["source"],
        created_by=request.user,
        used=False,
    )
    payload = copilot_ai.build_response(draft)
    payload["bullets"] = result.get("bullets") or []
    if result.get("language"):
        payload["language"] = result["language"]
    return JsonResponse(payload)


@login_required
@require_POST
def copilot_summary_api(request, report_id):
    return _copilot_draft_response(request, report_id, "summary")


@login_required
@require_POST
def copilot_reply_api(request, report_id):
    return _copilot_draft_response(request, report_id, "reply")


@login_required
@require_POST
def copilot_resolution_note_api(request, report_id):
    return _copilot_draft_response(request, report_id, "resolution_note")


@login_required
@require_GET
def copilot_my_route_api(request):
    if not feature_enabled("COPILOT"):
        return JsonResponse({"success": False, "error": "Copilot is not available."}, status=404)
    profile = get_profile(request.user)
    if profile.role != "officer":
        return JsonResponse(
            {"success": False, "error": "Only field officers can plan a route."},
            status=403,
        )
    if exceeded(
        f"copilot-route:{request.user.id}",
        getattr(settings, "COPILOT_ROUTE_RATE_LIMIT", "60/hour"),
    ):
        return JsonResponse(
            {"success": False, "error": "Too many route requests. Try again later."},
            status=429,
        )
    raw_lat = (request.GET.get("start_lat") or "").strip()
    raw_lng = (request.GET.get("start_lng") or "").strip()
    start_lat = start_lng = None
    if raw_lat or raw_lng:
        if not (raw_lat and raw_lng):
            return JsonResponse(
                {"success": False, "error": "Provide both start_lat and start_lng."},
                status=400,
            )
        try:
            start_lat, start_lng = float(raw_lat), float(raw_lng)
        except (TypeError, ValueError):
            return JsonResponse(
                {"success": False, "error": "Start coordinates are invalid."},
                status=400,
            )
        if not (-90 <= start_lat <= 90 and -180 <= start_lng <= 180):
            return JsonResponse(
                {"success": False, "error": "Start coordinates are invalid."},
                status=400,
            )
    reports = list(
        Report.objects.filter(
            assigned_to=request.user,
            latitude__isnull=False,
            longitude__isnull=False,
        )
        .exclude(status__in=("resolved", "confirmed"))
        .order_by(F("sla_due").asc(nulls_last=True), "-priority_score", "-created_at", "id")
    )
    payload = copilot_routes.build_route(reports, start_lat=start_lat, start_lng=start_lng)
    return JsonResponse({"success": True, **payload})


@login_required
@require_POST
def assign_report(request, pk):
    report = get_object_or_404(Report, pk=pk)
    if not perm.can_assign(request.user, report):
        messages.error(request, "You don't have permission to assign that report.")
        return redirect("dashboard")
    if not report.state:
        messages.error(request, "Set the report's state before assigning an officer.")
        return redirect("detail", pk=pk)
    officer_id = request.POST.get("officer", "")
    try:
        officer = User.objects.select_related("profile").get(pk=officer_id)
    except (User.DoesNotExist, TypeError, ValueError):
        messages.error(request, "Select an eligible field officer.")
        return redirect("detail", pk=pk)
    if not perm.is_eligible_officer(report, officer):
        messages.error(
            request,
            "That officer isn't eligible. Choose an officer in the report's state and department.",
        )
        return redirect("detail", pk=pk)

    with transaction.atomic():
        locked = Report.objects.select_for_update().get(pk=report.pk)
        old_status = locked.status
        actor_profile = get_profile(request.user)
        can_assign_status = "assigned" in allowed_transitions(locked, request.user, actor_profile)
        locked.assigned_to = officer
        if can_assign_status:
            transition_report(
                locked, "assigned", request.user, actor_profile, f"Assigned to {officer.username}"
            )
            locked.save(update_fields=["assigned_to", "updated_at"])
        else:
            locked.save(update_fields=["assigned_to", "updated_at"])
            StatusEvent.objects.create(
                report=locked,
                old_status=old_status,
                new_status=locked.status,
                actor=request.user,
                note=f"Reassigned to {officer.username}",
            )
        Notification.objects.create(
            user=officer,
            report=locked,
            message=f"Assigned report #{locked.id}: {locked.title[:60]}",
        )
    messages.success(request, f"Report #{report.id} assigned to {officer.username}.")
    return redirect("detail", pk=pk)


@login_required
@require_GET
def suggest_assignee(request, pk):
    report = get_object_or_404(Report, pk=pk)
    if not perm.can_assign(request.user, report):
        return JsonResponse({"success": False, "error": "Not permitted."}, status=403)
    if not report.state:
        return JsonResponse({"success": True, "officers": [], "reason": assign_reason(report)})
    officers = (
        User.objects.filter(profile__role="officer", profile__state=report.state)
        .select_related("profile")
        .annotate(
            load=Count(
                "assigned_reports",
                filter=Q(assigned_reports__status__in=("acknowledged", "assigned", "progress", "reopened")),
                distinct=True,
            )
        )
    )
    if report.department:
        officers = officers.filter(Q(profile__department=report.department) | Q(profile__department=""))
    rows = [
        {
            "id": officer.id,
            "username": officer.username,
            "department": officer.profile.department or "Any department",
            "load": officer.load,
        }
        for officer in officers.order_by("load", "username")[:5]
    ]
    payload = {"success": True, "officers": rows}
    if not rows:
        payload["reason"] = assign_reason(report)
    return JsonResponse(payload)


@login_required
def my_tasks(request):
    profile = get_profile(request.user)
    if profile.role != "officer":
        return redirect("dashboard" if perm.is_staff_role(request.user) else "mine")
    reports = list(
        Report.objects.filter(assigned_to=request.user)
        .select_related("citizen", "duplicate_of")
        .order_by(F("sla_due").asc(nulls_last=True), "-priority_score", "-created_at")
    )
    prediction_enabled = feature_enabled("PREDICTION")
    risk_filter = prediction_enabled and request.GET.get("risk") == "high"
    if prediction_enabled:
        tables = prediction.PredictionTables.load()
        for report in reports:
            report.sla_risk = prediction.breach_risk(report, tables=tables)
        if risk_filter:
            reports = [report for report in reports if prediction.is_high_risk(report.sla_risk)]
    return render(
        request,
        "my_tasks.html",
        {
            "reports": reports,
            "profile": profile,
            "copilot_enabled": feature_enabled("COPILOT"),
            "prediction_enabled": prediction_enabled,
            "risk_filter": risk_filter,
        },
    )


@login_required
def notifications(request):
    items = request.user.notifications.select_related("report").order_by("-created_at", "-pk")
    unread_items = items.filter(read=False)
    show_unread = request.GET.get("view") == "unread"
    page = Paginator(unread_items if show_unread else items, 20).get_page(request.GET.get("page"))
    return render(
        request,
        "notifications.html",
        {"notifications": page, "page_obj": page, "unread": unread_items.count(), "show_unread": show_unread},
    )


@login_required
@require_POST
def mark_notifications_read(request):
    request.user.notifications.filter(read=False).update(read=True)
    messages.success(request, "Notifications marked as read.")
    return redirect("notifications")


@login_required
@require_GET
def notifications_api(request):
    items = list(
        request.user.notifications.order_by("-created_at").values(
            "id", "message", "read", "report_id", "created_at"
        )[:20]
    )
    return JsonResponse({"unread": request.user.notifications.filter(read=False).count(), "items": items})


@login_required
@require_POST
def confirm_report(request, pk):
    report = get_object_or_404(Report, pk=pk)
    profile = get_profile(request.user)
    if report.citizen_id != request.user.id or report.status != "resolved":
        messages.error(request, "That report can't be confirmed right now.")
        return redirect("detail", pk=pk)
    try:
        transition_report(report, "confirmed", request.user, profile, "Resident confirmed resolution")
    except InvalidTransition as exc:
        messages.error(request, str(exc))
        return redirect("detail", pk=pk)
    rating = request.POST.get("rating")
    if rating in {"1", "2", "3", "4", "5"}:
        report.rating = int(rating)
    report.rating_feedback = (request.POST.get("feedback") or "").strip()[:1000]
    report.save(update_fields=["rating", "rating_feedback", "updated_at"])
    messages.success(request, "Thanks — the resolution is confirmed.")
    return redirect("detail", pk=pk)


@login_required
@require_POST
def reopen_report(request, pk):
    report = get_object_or_404(Report, pk=pk)
    profile = get_profile(request.user)
    if report.citizen_id != request.user.id:
        messages.error(request, "You can only reopen your own reports.")
        return redirect("mine")
    try:
        transition_report(report, "reopened", request.user, profile, "Resident reopened report")
    except InvalidTransition as exc:
        messages.error(request, str(exc))
        return redirect("detail", pk=pk)
    notifier.notify_reopen_staff(report, actor=request.user)
    messages.success(request, "Report reopened. Staff have been notified.")
    return redirect("detail", pk=pk)


@login_required
@require_GET
def assistant_api(request):
    """Small, deterministic assistant grounded in the signed-in user's scope."""
    query = (request.GET.get("q", "") or "").lower()[:200]
    profile = get_profile(request.user)
    scope = (
        perm.staff_scope(profile)
        if perm.is_staff_role(request.user)
        else Report.objects.filter(citizen=request.user)
    )
    if "critical" in query:
        count = scope.filter(priority="critical").exclude(status__in=("resolved", "confirmed")).count()
        return JsonResponse({"answer": f"There are {count} unresolved critical reports in your scope."})
    if "my report" in query or ("where" in query and "report" in query):
        mine = Report.objects.filter(citizen=request.user).order_by("-created_at")[:3]
        if not mine:
            return JsonResponse({"answer": "You have no reports yet. Use Report Issue to file one."})
        return JsonResponse(
            {
                "answer": "Your latest: "
                + "; ".join(f"#{item.id} {item.title} ({item.get_status_display()})" for item in mine)
            }
        )
    if "how" in query and "report" in query:
        return JsonResponse(
            {
                "answer": (
                    "Open Report Issue, add a photo, describe the problem, pin the location, "
                    "and submit. A triage suggestion is shown before staff act."
                )
            }
        )
    if "sla" in query or "overdue" in query or "breach" in query:
        count = scope.filter(sla_due__lt=timezone.now()).exclude(status__in=("resolved", "confirmed")).count()
        return JsonResponse({"answer": f"{count} reports are past their SLA target in your scope."})
    return JsonResponse(
        {
            "answer": f"I can see {scope.count()} reports in your scope. Ask about critical reports, "
            "your reports, SLA breaches, or how to report."
        }
    )


def _daily_briefing(qs):
    since = timezone.now() - timedelta(days=1)
    new = qs.filter(created_at__gte=since).count()
    critical = qs.filter(priority="critical").exclude(status__in=("resolved", "confirmed")).count()
    overdue = qs.filter(sla_due__lt=timezone.now()).exclude(status__in=("resolved", "confirmed")).count()
    hotspots = list(
        qs.filter(created_at__gte=timezone.now() - timedelta(days=7))
        .exclude(state="")
        .values("state")
        .annotate(c=Count("id"))
        .order_by("-c")[:3]
    )
    return {"new_24h": new, "critical_open": critical, "overdue": overdue, "hotspots": hotspots}


@login_required
@require_GET
def briefing_api(request):
    profile = get_profile(request.user)
    if not perm.is_staff_role(request.user):
        return JsonResponse({"success": False}, status=403)
    return JsonResponse({"success": True, "briefing": _daily_briefing(perm.staff_scope(profile))})


@login_required
@require_GET
def ai_status_api(request, pk):
    report = get_object_or_404(Report, pk=pk)
    if not perm.can_view_report(request.user, report):
        return JsonResponse({"success": False}, status=403)
    analysis = report.analyses.order_by("-created_at").first()
    if not analysis:
        return JsonResponse({"success": True, "pending": True})
    return JsonResponse(
        {"success": True, "pending": False, "source": analysis.source, "payload": analysis.payload}
    )


@login_required
@require_GET
def ai_job_api(request, pk):
    job = get_object_or_404(AIJob, pk=pk)
    if not perm.can_view_ai_job(request.user, job):
        return JsonResponse({"success": False}, status=403)
    return JsonResponse(
        {
            "success": True,
            "job": {
                "id": job.id,
                "feature": job.feature,
                "report": job.report_id,
                "status": job.status,
                "result": job.result,
                "error": job.error,
                "created_at": job.created_at.isoformat(),
                "finished_at": job.finished_at.isoformat() if job.finished_at else None,
            },
        }
    )


@login_required
@require_GET
def console(request):
    profile = get_profile(request.user)
    if profile.role != "superadmin":
        return redirect("dashboard" if perm.is_staff_role(request.user) else "mine")
    states = (
        Report.objects.exclude(state="")
        .values("state")
        .annotate(
            total=Count("id"),
            resolved=Count("id", filter=Q(status__in=("resolved", "confirmed"))),
            avg_rating=Avg("rating"),
            breached=Count(
                "id", filter=Q(sla_due__lt=timezone.now()) & ~Q(status__in=("resolved", "confirmed"))
            ),
            open=Count("id", filter=~Q(status__in=("resolved", "confirmed"))),
        )
        .order_by("-total")
    )
    rows = [
        {
            "state": row["state"],
            "total": row["total"],
            "resolved": row["resolved"],
            "sla_ok": (
                round(100 * (row["total"] - row["breached"]) / row["total"], 1) if row["total"] else 100
            ),
            "avg_rating": round(row["avg_rating"], 1) if row["avg_rating"] else None,
            "open": row["open"],
        }
        for row in states
    ]
    rows.sort(key=lambda item: (item["sla_ok"], item["resolved"]), reverse=True)
    ai = AIAnalysis.objects.aggregate(
        total=Count("id"),
        gemini=Count("id", filter=Q(source="gemini")),
        avg_ms=Avg("latency_ms"),
        low_conf=Count("id", filter=Q(confidence__lt=0.5)),
    )
    queue = {
        "reported": Report.objects.filter(status="reported").count(),
        "active": Report.objects.filter(status__in=("acknowledged", "assigned", "progress")).count(),
        "reopened": Report.objects.filter(status="reopened").count(),
        "needs_review": Report.objects.filter(needs_review=True).count(),
    }
    prediction_enabled = feature_enabled("PREDICTION")
    hotspots = list(HotspotSnapshot.objects.all()[:20]) if prediction_enabled else []
    equity_enabled = feature_enabled("EQUITY")
    equity_states, equity_cells = equity.public_rows() if equity_enabled else ([], [])
    audit = StatusEvent.objects.select_related("report", "actor").order_by("-created_at")[:30]
    return render(
        request,
        "console.html",
        {
            "profile": profile,
            "rows": rows,
            "ai": ai,
            "queue": queue,
            "audit": audit,
            "prediction_enabled": prediction_enabled,
            "hotspots": hotspots,
            "equity_enabled": equity_enabled,
            "equity_states": equity_states,
            "equity_cells": equity_cells,
        },
    )


def healthz(request):
    return JsonResponse({"ok": True})


def readyz(request):
    try:
        Report.objects.exists()
    except Exception:
        log.exception("Readiness check failed")
        return JsonResponse({"ok": False, "database": "unavailable"}, status=503)
    return JsonResponse({"ok": True, "database": "ok"})


@login_required
@require_POST
def bulk_update(request):
    profile = get_profile(request.user)
    if not perm.is_staff_role(request.user):
        return redirect("mine")
    ids = [int(value) for value in request.POST.getlist("ids") if str(value).isdigit()][:100]
    action = request.POST.get("action", "")
    updated, skipped = 0, 0
    notify_reports = []
    with transaction.atomic():
        for report in Report.objects.select_for_update().filter(pk__in=ids):
            changed = False
            if action.startswith("status:"):
                next_status = action.split(":", 1)[1]
                if perm.can_change_status(request.user, report):
                    try:
                        transition_report(report, next_status, request.user, profile, "Bulk status update")
                        notify_reports.append(report)
                        changed = True
                    except InvalidTransition:
                        pass
            elif action.startswith("priority:") and perm.can_assign(request.user, report):
                next_priority = action.split(":", 1)[1]
                if next_priority in dict(Report.PRIORITY):
                    old_priority = report.priority
                    report.priority = next_priority
                    report.sla_due = _sla_due(next_priority)
                    report.save(update_fields=["priority", "sla_due", "updated_at"])
                    StatusEvent.objects.create(
                        report=report,
                        old_status=report.status,
                        new_status=report.status,
                        actor=request.user,
                        note=f"Bulk priority {old_priority} -> {next_priority}",
                    )
                    changed = True
            updated += int(changed)
            skipped += int(not changed)
    for report in notify_reports:
        notify_status_change(report)
    if updated:
        messages.success(request, f"Updated {updated} report(s).")
    if skipped:
        messages.warning(
            request, f"Skipped {skipped} report(s) that were out of scope or not transitionable."
        )
    return redirect("dashboard")


def _cluster_forbidden():
    return HttpResponseForbidden("You don't have permission to manage this issue group.")


@login_required
@require_POST
def accept_cluster(request, pk):
    if not feature_enabled("CLUSTERING"):
        return HttpResponse(status=404)
    cluster = get_object_or_404(IssueCluster, pk=pk)
    if not perm.can_manage_cluster(request.user, cluster):
        return _cluster_forbidden()
    linked = clustering.accept_cluster(cluster.pk, request.user)
    if linked:
        messages.success(
            request,
            f"Accepted issue group #{cluster.pk}: linked {len(linked)} report(s).",
        )
    else:
        messages.info(request, "There were no pending reports to link for that group.")
    return redirect("dashboard")


@login_required
@require_POST
def reject_cluster(request, pk):
    if not feature_enabled("CLUSTERING"):
        return HttpResponse(status=404)
    cluster = get_object_or_404(IssueCluster, pk=pk)
    if not perm.can_manage_cluster(request.user, cluster):
        return _cluster_forbidden()
    rejected = clustering.reject_cluster(cluster.pk, request.user)
    if rejected:
        messages.success(
            request,
            f"Rejected {len(rejected)} pending suggestion(s) for issue group #{cluster.pk}.",
        )
    else:
        messages.info(request, "There were no pending suggestions to reject.")
    return redirect("dashboard")


@login_required
@require_POST
def accept_cluster_suggestion(request, pk):
    if not feature_enabled("CLUSTERING"):
        return HttpResponse(status=404)
    suggestion = get_object_or_404(ClusterSuggestion.objects.select_related("cluster"), pk=pk)
    if suggestion.cluster_id is None:
        return HttpResponse(status=404)
    if not perm.can_manage_cluster(request.user, suggestion.cluster):
        return _cluster_forbidden()
    linked = clustering.accept_suggestion(suggestion.pk, request.user)
    if linked is not None:
        messages.success(
            request,
            f"Linked report #{linked.pk} to issue group #{suggestion.cluster_id}.",
        )
    else:
        messages.info(request, "That suggestion could not be accepted.")
    return redirect("dashboard")


@login_required
@require_POST
def reject_cluster_suggestion(request, pk):
    if not feature_enabled("CLUSTERING"):
        return HttpResponse(status=404)
    suggestion = get_object_or_404(ClusterSuggestion.objects.select_related("cluster"), pk=pk)
    if suggestion.cluster_id is None:
        return HttpResponse(status=404)
    if not perm.can_manage_cluster(request.user, suggestion.cluster):
        return _cluster_forbidden()
    rejected = clustering.reject_suggestion(suggestion.pk, request.user)
    if rejected is not None:
        messages.success(request, f"Rejected suggestion for report #{rejected.report_id}.")
    else:
        messages.info(request, "That suggestion could not be rejected.")
    return redirect("dashboard")


@login_required
@require_POST
def remove_cluster_report(request, pk):
    if not feature_enabled("CLUSTERING"):
        return HttpResponse(status=404)
    cluster = get_object_or_404(IssueCluster, pk=pk)
    if not perm.can_manage_cluster(request.user, cluster):
        return _cluster_forbidden()
    report_id = request.POST.get("report_id", "")
    if not str(report_id).isdigit():
        return HttpResponse("Choose a report to remove.", status=400)
    removed = clustering.remove_report_from_cluster(cluster.pk, int(report_id), request.user)
    if removed:
        messages.success(request, f"Removed report #{report_id} from issue group #{cluster.pk}.")
    else:
        messages.info(request, "That report is not part of this issue group.")
    return redirect("dashboard")


@login_required
@require_POST
def apply_cluster_action(request, pk):
    if not feature_enabled("CLUSTERING"):
        return HttpResponse(status=404)
    cluster = get_object_or_404(IssueCluster, pk=pk)
    if not perm.can_manage_cluster(request.user, cluster):
        return _cluster_forbidden()
    new_status = (request.POST.get("status") or "").strip()
    officer_id = (request.POST.get("officer") or "").strip()
    if new_status and new_status not in dict(Report.STATUS):
        messages.error(request, "Choose a valid status for the group.")
        return redirect("dashboard")
    officer = None
    if officer_id:
        try:
            officer = User.objects.select_related("profile").get(pk=officer_id)
        except (User.DoesNotExist, TypeError, ValueError):
            messages.error(request, "Select an eligible field officer.")
            return redirect("dashboard")
    if not new_status and officer is None:
        messages.error(request, "Choose a status action or an officer for the group.")
        return redirect("dashboard")
    note_parts = []
    if new_status:
        note_parts.append(f"status {new_status.replace('_', ' ')}")
    if officer is not None:
        note_parts.append(f"assign {officer.username}")
    profile = get_profile(request.user)
    updated, skipped = clustering.apply_to_cluster(
        cluster,
        request.user,
        profile,
        new_status=new_status,
        officer=officer,
        note=", ".join(note_parts),
    )
    if new_status:
        for member in updated:
            notify_status_change(member)
    if updated:
        messages.success(
            request,
            f"Applied to {len(updated)} report(s) in issue group #{cluster.pk}.",
        )
    if skipped:
        labels = []
        for item in skipped:
            report = item.get("report")
            if report is not None:
                labels.append(f"#{report.pk} {report.title[:40]}")
            else:
                labels.append("issue group")
        messages.warning(
            request,
            f"Skipped {len(skipped)} member(s) where the action was not allowed: " + ", ".join(labels) + ".",
        )
    return redirect("dashboard")


@login_required
@require_GET
def export_csv(request):
    profile = get_profile(request.user)
    if profile.role not in ("admin", "superadmin"):
        messages.error(request, "CSV export is limited to state administrators.")
        return redirect("dashboard")
    qs = (
        _filtered_staff_queue(request, profile)
        .select_related("citizen", "assigned_to")
        .order_by("-created_at")[:CSV_MAX_ROWS]
    )
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="civicconnect_reports.csv"'
    writer = csv.writer(response)
    writer.writerow(
        [
            "id",
            "title",
            "category",
            "priority",
            "priority_score",
            "status",
            "state",
            "department",
            "assigned_to",
            "citizen",
            "created_at",
            "resolved_at",
            "sla_due",
            "address",
        ]
    )
    for report in qs:
        writer.writerow(
            _csv_safe(value)
            for value in [
                report.id,
                report.title,
                report.category,
                report.priority,
                report.priority_score,
                report.status,
                report.state,
                report.department,
                report.assigned_to.username if report.assigned_to else "",
                report.citizen.username,
                report.created_at.isoformat(),
                report.resolved_at.isoformat() if report.resolved_at else "",
                report.sla_due.isoformat() if report.sla_due else "",
                report.address,
            ]
        )
    return response
