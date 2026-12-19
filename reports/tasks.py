"""Small optional background dispatcher for non-critical side effects.

This project deliberately has no Celery/Redis worker requirement. When
``BACKGROUND_TASKS=True`` is configured, outbound side effects such as email
run on a bounded thread pool so a slow SMTP server never blocks a request.
The default is synchronous execution, which keeps tests and local dev simple.
"""

import atexit
import logging
from concurrent.futures import ThreadPoolExecutor

from django.conf import settings

log = logging.getLogger(__name__)
_executor = None


def _get_executor():
    global _executor
    if _executor is None:
        _executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="civic-task")
        atexit.register(_executor.shutdown, wait=False)
    return _executor


def _safe_call(func, args, kwargs):
    try:
        return func(*args, **kwargs)
    except Exception:
        log.exception("Background task %s failed", getattr(func, "__name__", func))
        return None


def run_task(func, *args, **kwargs):
    """Run ``func`` in the background pool when enabled, otherwise inline."""
    if getattr(settings, "BACKGROUND_TASKS", False):
        return _get_executor().submit(_safe_call, func, args, kwargs)
    return _safe_call(func, args, kwargs)
