"""Background dispatcher: Redis Queue in production, inline in tests/dev.

``enqueue`` runs work synchronously when ``BACKGROUND_TASKS`` is false, while
tests run, or when no Redis URL is configured. Otherwise it queues the work
after the current transaction commits and retries transient failures with
increasing delays.
"""

import logging
import sys
import time

from django.conf import settings
from django.db import transaction

log = logging.getLogger(__name__)
RETRY_DELAYS = (5, 15, 30)


def _running_tests():
    return bool(getattr(settings, "RUNNING_TESTS", False)) or "test" in sys.argv


def _safe_call(func, args, kwargs):
    try:
        return func(*args, **kwargs)
    except Exception:  # background work must never break a request
        log.exception("Background task %s failed", getattr(func, "__name__", func))
        return None


def _with_retries(func, args, kwargs):
    """Worker-side retry wrapper: initial attempt plus up to three retries."""
    for attempt in range(len(RETRY_DELAYS) + 1):
        try:
            return func(*args, **kwargs)
        except Exception:  # retry, then surface to the worker log
            if attempt >= len(RETRY_DELAYS):
                log.exception("Background task %s failed permanently", getattr(func, "__name__", func))
                raise
            delay = RETRY_DELAYS[attempt]
            log.warning(
                "Background task %s failed; retrying in %ss",
                getattr(func, "__name__", func),
                delay,
            )
            time.sleep(delay)
    return None


def _queue_configured():
    return bool(getattr(settings, "REDIS_URL", ""))


def enqueue(func, *args, queue="default", **kwargs):
    """Run ``func`` now, or enqueue it after commit when a worker is configured."""
    if not getattr(settings, "BACKGROUND_TASKS", False) or _running_tests() or not _queue_configured():
        return _safe_call(func, args, kwargs)

    def _dispatch():
        try:
            from django_rq import get_queue

            return get_queue(queue).enqueue(_with_retries, func, args, kwargs)
        except Exception:  # queue outage must degrade to inline work
            log.exception(
                "Could not enqueue %s; running it inline",
                getattr(func, "__name__", func),
            )
            return _safe_call(func, args, kwargs)

    transaction.on_commit(_dispatch)
    return None


def run_task(func, *args, **kwargs):
    """Backwards-compatible alias used by older call sites."""
    return enqueue(func, *args, **kwargs)
