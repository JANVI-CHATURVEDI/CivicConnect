"""Citizen and staff notifications. Email delivery is best-effort and off the DB path."""

import logging

from django.conf import settings
from django.contrib.auth.models import User
from django.core.mail import send_mail

from .models import Notification
from .tasks import run_task

log = logging.getLogger(__name__)


def _safe_send_mail(subject, message, recipient_list):
    try:
        send_mail(
            subject=subject,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=recipient_list,
            fail_silently=False,
        )
    except Exception:
        # Email is a notification channel, not the system of record.
        log.exception("Notification email failed for %s", recipient_list)


def _send_status_email(email, username, report_id, title, status_label):
    _safe_send_mail(
        subject=f"Your report #{report_id} is now {status_label}",
        message=(
            f"Hi {username},\n\n"
            f'Your report "{title}" is now: {status_label}.\n\n'
            f"View it at {settings.SITE_URL}/reports/{report_id}/\n\nCivicConnect"
        ),
        recipient_list=[email],
    )


def _send_staff_email(email, username, report):
    _safe_send_mail(
        subject=f"Report #{report['id']} was reopened and needs attention",
        message=(
            f"Hi {username},\n\n"
            f"Report #{report['id']} \"{report['title']}\" was reopened by the reporter "
            f"and is now: {report['status_label']}.\n\n"
            f"Review it at {settings.SITE_URL}/reports/{report['id']}/\n\nCivicConnect"
        ),
        recipient_list=[email],
    )


def notify_status_change(report):
    """Tell the reporter their report status changed."""
    Notification.objects.create(
        user=report.citizen,
        report=report,
        message=f"Report #{report.id} is now {report.get_status_display()}",
    )
    email = getattr(report.citizen, "email", "")
    if not email:
        return
    run_task(
        _send_status_email,
        email,
        report.citizen.username,
        report.id,
        report.title,
        report.get_status_display(),
    )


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
            run_task(_send_staff_email, user.email, user.username, context)
