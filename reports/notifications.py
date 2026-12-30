"""Citizen and staff notifications. Email delivery is best-effort and off the DB path."""

import logging

import requests
from django.conf import settings
from django.contrib.auth.models import User
from django.core.mail import send_mail

from . import sms as sms_service
from .ai import translate as translate_service
from .ai.flags import feature_enabled
from .constants import SAFETY_TYPES
from .models import ChannelLink, Notification, Profile
from .tasks import enqueue

log = logging.getLogger(__name__)


def _localise_notification_text(text, user_or_language, source_lang=None):
    """Best-effort translation for notifications; never raises or blocks sending."""
    original = str(text or "")
    try:
        if hasattr(user_or_language, "preferred_language") or hasattr(user_or_language, "profile"):
            return translate_service.localise_for_user(original, user_or_language, source_lang=source_lang)
        target = translate_service.normalise_language(user_or_language)
        if not target:
            return original
        return translate_service.notify_translate(
            original,
            target,
            source_lang=source_lang,
            timeout=float(getattr(settings, "TRANSLATION_NOTIFY_TIMEOUT_S", 2)),
        )
    except Exception as error:
        log.warning("Notification translation failed (%s)", type(error).__name__)
        return original


def _preferred_language_for(user):
    try:
        return translate_service.preferred_language(user)
    except Exception as error:
        log.warning("Notification language lookup failed (%s)", type(error).__name__)
        return "en"


def _safe_send_mail(subject, message, recipient_list):
    try:
        send_mail(
            subject=subject,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=recipient_list,
            fail_silently=False,
        )
    except Exception as error:
        log.warning("Notification email delivery failed (%s)", type(error).__name__)


def _send_status_email(email, username, report_id, title, status_label, language=None):
    subject = f"Your report #{report_id} is now {status_label}"
    message = (
        f"Hi {username},\n\n"
        f'Your report "{title}" is now: {status_label}.\n\n'
        f"View it at {settings.SITE_URL}/reports/{report_id}/\n\nCivicConnect"
    )
    if language:
        subject = _localise_notification_text(subject, language, source_lang="en")
        message = _localise_notification_text(message, language, source_lang="en")
    _safe_send_mail(
        subject=subject,
        message=message,
        recipient_list=[email],
    )


def _send_status_telegram(chat_id, report_id, message, markup=None):
    from .channels.telegram import send_message

    ok = send_message(chat_id, message, reply_markup=markup)
    log.info("Telegram status notification for report #%s ok: %s", report_id, str(ok).lower())


def _send_staff_email(email, username, report):
    _safe_send_mail(
        subject=f"Report #{report['id']} was reopened and needs attention",
        message=(
            f"Hi {username},\n\n"
            f'Report #{report["id"]} "{report["title"]}" was reopened by the reporter '
            f"and is now: {report['status_label']}.\n\n"
            f"Review it at {settings.SITE_URL}/reports/{report['id']}/\n\nCivicConnect"
        ),
        recipient_list=[email],
    )


def notify_status_change(report):
    """Tell the reporter their report status changed."""
    status_label = report.get_status_display()
    raw_message = f"Report #{report.id} is now {status_label}"
    message = _localise_notification_text(raw_message, report.citizen, source_lang="en")
    Notification.objects.create(
        user=report.citizen,
        report=report,
        message=message[:255],
    )
    email = getattr(report.citizen, "email", "")
    if email:
        enqueue(
            _send_status_email,
            email,
            report.citizen.username,
            report.id,
            report.title,
            status_label,
            _preferred_language_for(report.citizen),
        )
    if feature_enabled("CHANNELS"):
        link = ChannelLink.objects.filter(user=report.citizen, channel="telegram").first()
        if link:
            from .channels import messages as channel_messages

            site_url = getattr(settings, "SITE_URL", "").rstrip("/")
            raw_telegram_text = channel_messages.status_change_text(report, site_url)
            telegram_text = _localise_notification_text(raw_telegram_text, report.citizen, source_lang="en")
            enqueue(
                _send_status_telegram,
                link.external_id,
                report.id,
                telegram_text,
                channel_messages.status_change_keyboard(report),
            )


def _send_suspicious_resolution_email(email, username, report):
    _safe_send_mail(
        subject=f"Resolution check flagged report #{report['id']} for review",
        message=(
            f"Hi {username},\n\n"
            f"An automated resolution check flagged report #{report['id']} "
            f'"{report["title"]}" as suspicious and needs a staff review.\n\n'
            "This is a suggestion only. The report status was not changed and the "
            "reporter was not notified of the flag.\n\n"
            f"Review it at {settings.SITE_URL}/reports/{report['id']}/\n\nCivicConnect"
        ),
        recipient_list=[email],
    )


def notify_suspicious_resolution(check):
    """Notify state admins in the report's state about a suspicious check."""
    report = check.report
    if not report.state:
        return
    admins = list(
        User.objects.filter(profile__role="admin", profile__state=report.state)
        .exclude(pk=report.citizen_id)
        .only("id", "username", "email")
    )
    if not admins:
        return
    Notification.objects.bulk_create(
        [
            Notification(
                user=admin_user,
                report=report,
                message=(f"Resolution check flagged report #{report.id} for review: {report.title[:100]}"),
            )
            for admin_user in admins
        ]
    )
    context = {"id": report.id, "title": report.title[:120]}
    for admin_user in admins:
        if admin_user.email:
            enqueue(_send_suspicious_resolution_email, admin_user.email, admin_user.username, context)


def _send_sla_risk_email(email, username, report):
    _safe_send_mail(
        subject=f"Report #{report['id']} is at {report['label'].lower()} SLA risk",
        message=(
            f"Hi {username},\n\n"
            f'Report #{report["id"]} "{report["title"]}" is predicted to have a '
            f"{report['percent']}% risk of breaching its SLA target ({report['label']}).\n\n"
            f"Review it at {settings.SITE_URL}/reports/{report['id']}/\n\nCivicConnect"
        ),
        recipient_list=[email],
    )


def sla_risk_recipients(report):
    """Assigned officer, or state admins when the report is unassigned."""
    if report.assigned_to_id:
        officer = User.objects.filter(pk=report.assigned_to_id).only("id", "username", "email").first()
        return [officer] if officer else []
    return unassigned_intake_recipients(report)


def notify_sla_risk(report, recipients, risk):
    """Create in-app notifications and best-effort emails after commit."""
    label = risk.get("label", "High")
    percent = risk.get("percent", 0)
    message = f"Report #{report.id} has {label.lower()} SLA risk ({percent}%)."
    if len(message) > 255:
        message = message[:255]
    notifications = [
        Notification(user=user, report=report, message=message) for user in recipients if user is not None
    ]
    if notifications:
        Notification.objects.bulk_create(notifications)
    context = {
        "id": report.id,
        "title": report.title[:120],
        "label": label,
        "percent": percent,
    }
    for user in recipients:
        if user is not None and user.email:
            enqueue(_send_sla_risk_email, user.email, user.username, context)


def notify_reopen_staff(report, actor=None):
    """Notify responsible staff (not the reporter) that a report was reopened."""
    targets = {}
    if report.assigned_to_id:
        assigned = User.objects.filter(pk=report.assigned_to_id).only("id", "username", "email").first()
        if assigned:
            targets[assigned.id] = assigned
    state_admins = User.objects.filter(
        profile__role="admin",
        profile__state=report.state,
    ).only("id", "username", "email")
    for admin_user in state_admins:
        targets[admin_user.id] = admin_user
    for superadmin in User.objects.filter(profile__role="superadmin").only("id", "username", "email"):
        targets[superadmin.id] = superadmin
    if actor is not None:
        targets.pop(actor.id, None)
    targets.pop(report.citizen_id, None)
    if not targets:
        return
    message = f"Report #{report.id} was reopened: {report.title[:120]}"
    Notification.objects.bulk_create(
        [Notification(user=user, report=report, message=message) for user in targets.values()]
    )
    context = {
        "id": report.id,
        "title": report.title[:120],
        "status_label": report.get_status_display(),
    }
    for user in targets.values():
        if user.email:
            enqueue(_send_staff_email, user.email, user.username, context)


def _safety_alert_context(report):
    labels = dict(SAFETY_TYPES)
    label = labels.get(report.safety_type, "") or "Safety hazard"
    return {
        "id": report.id,
        "type_label": label,
        "url": f"{settings.SITE_URL}/reports/{report.id}/",
    }


def safety_alert_recipients(report):
    """Assigned officer, or matching department officers in state, plus intake owners."""
    if report.routing_issue:
        return unassigned_intake_recipients(report)
    targets = {}
    if report.assigned_to_id:
        assigned = User.objects.filter(pk=report.assigned_to_id).only("id", "username", "email").first()
        if assigned:
            targets[assigned.id] = assigned
    elif report.state:
        officers = User.objects.filter(
            profile__role="officer",
            profile__state=report.state,
        )
        if report.department:
            officers = officers.filter(profile__department=report.department)
        for officer in officers.only("id", "username", "email"):
            targets[officer.id] = officer
    for intake_owner in unassigned_intake_recipients(report):
        targets[intake_owner.id] = intake_owner
    targets.pop(report.citizen_id, None)
    return list(targets.values())


def _send_safety_alert_email(email, username, context):
    _safe_send_mail(
        subject=f"Safety-critical report #{context['id']} needs acknowledgement",
        message=(
            f"Hi {username},\n\n"
            f"Report #{context['id']} was flagged safety-critical "
            f"({context['type_label']}) and needs immediate acknowledgement.\n\n"
            f"Open it at {context['url']}\n\n"
            'Open the report and press "I have seen this" to acknowledge.\n\n'
            "CivicConnect"
        ),
        recipient_list=[email],
    )


def send_staff_telegram_alert(context):
    """Short staff alert with no citizen data: report id, hazard type and link."""
    chat_id = getattr(settings, "STAFF_ALERT_TELEGRAM_CHAT_ID", "")
    token = getattr(settings, "TELEGRAM_BOT_TOKEN", "")
    if not chat_id or not token:
        return False
    text = f"Safety-critical report #{context['id']} ({context['type_label']}): {context['url']}"
    try:
        response = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text},
            timeout=5,
        )
        return 200 <= int(getattr(response, "status_code", 0)) < 300
    except Exception:
        log.warning("Telegram staff alert failed for report #%s", context.get("id"))
        return False


def _send_safety_sms(recipients, context):
    user_ids = [user.id for user in recipients if getattr(user, "id", None)]
    if not user_ids:
        return
    profiles = (
        Profile.objects.filter(
            user_id__in=user_ids,
            sms_opt_in=True,
            role__in=("officer", "admin", "superadmin"),
        )
        .exclude(phone="")
        .only("phone")
    )
    text = (
        f"CivicConnect safety alert: report #{context['id']} "
        f"({context['type_label']}) needs acknowledgement. {context['url']}"
    )
    for profile in profiles:
        sms_service.send_sms(profile.phone, text)


def notify_safety_critical(report):
    """In-app + email alerts to the right staff, optional Telegram and SMS."""
    recipients = safety_alert_recipients(report)
    context = _safety_alert_context(report)
    message = (f"Safety-critical report #{report.id} ({context['type_label']}) needs acknowledgement.")[:255]
    if recipients:
        Notification.objects.bulk_create(
            [Notification(user=user, report=report, message=message) for user in recipients]
        )
        for user in recipients:
            if user.email:
                enqueue(
                    _send_safety_alert_email,
                    user.email,
                    user.username,
                    context,
                )
    send_staff_telegram_alert(context)
    _send_safety_sms(recipients, context)


def safety_escalation_recipients(report, stage):
    """Return opted-in staff profiles who should receive safety escalations."""
    targets = {}
    if stage == 1 and report.state and not report.routing_issue:
        for admin_user in User.objects.filter(
            profile__role="admin",
            profile__state=report.state,
        ).only("id", "username", "email"):
            targets[admin_user.id] = admin_user
    for superadmin in User.objects.filter(profile__role="superadmin").only("id", "username", "email"):
        targets[superadmin.id] = superadmin
    targets.pop(report.citizen_id, None)
    return list(targets.values())


def _send_safety_escalation_email(email, username, context):
    _safe_send_mail(
        subject=f"ESCALATED: safety-critical report #{context['id']} is still unacknowledged",
        message=(
            f"Hi {username},\n\n"
            f"Report #{context['id']} ({context['type_label']}) is still unacknowledged "
            f"after the safety time limit (escalation stage {context['stage']}).\n\n"
            f"Open it at {context['url']}\n\nCivicConnect"
        ),
        recipient_list=[email],
    )


def notify_safety_escalation(report, stage):
    """Escalate an unacknowledged safety report once per stage."""
    recipients = safety_escalation_recipients(report, stage)
    if not recipients:
        return
    context = _safety_alert_context(report)
    context["stage"] = stage
    message = (
        f"ESCALATED: safety-critical report #{report.id} ({context['type_label']}) "
        f"is still unacknowledged (stage {stage})."
    )[:255]
    Notification.objects.bulk_create(
        [Notification(user=user, report=report, message=message) for user in recipients]
    )
    for user in recipients:
        if user.email:
            enqueue(
                _send_safety_escalation_email,
                user.email,
                user.username,
                context,
            )


def unassigned_intake_recipients(report):
    active = User.objects.filter(is_active=True).exclude(pk=report.citizen_id)
    if report.state and not report.routing_issue:
        state_admins = list(active.filter(profile__role="admin", profile__state=report.state))
        if state_admins:
            return state_admins
    return list(active.filter(profile__role="superadmin"))


def notify_unassigned_intake(report):
    if report.assigned_to_id:
        return
    message = (
        f"Report #{report.pk} needs manual routing."
        if report.routing_issue
        else f"Report #{report.pk} is waiting for an officer."
    )
    Notification.objects.bulk_create(
        [
            Notification(user=recipient, report=report, message=message)
            for recipient in unassigned_intake_recipients(report)
        ]
    )


def notify_unassigned_overdue(report):
    recipients = User.objects.filter(is_active=True, profile__role="superadmin").exclude(pk=report.citizen_id)
    if not recipients.exists():
        return False
    Notification.objects.bulk_create(
        [
            Notification(
                user=user, report=report, message=f"Unassigned report #{report.pk} is past its SLA target."
            )
            for user in recipients
        ]
    )
    return True
