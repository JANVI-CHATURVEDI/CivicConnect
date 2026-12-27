#!/bin/sh
set -eu

if [ "${RUN_MIGRATIONS:-1}" = "0" ]; then
    exec "$@"
fi

python - <<'PY'
import os
import sys
import time

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "civicconnect.settings")
django.setup()

from django.db import connection  # noqa: E402

last_error = None
for attempt in range(30):
    try:
        connection.ensure_connection()
        print("Database connection ready.")
        break
    except Exception as exc:  # pragma: no cover - container bootstrap path
        last_error = exc
        print(f"Waiting for database ({attempt + 1}/30)...")
        time.sleep(2)
else:
    print(f"Database did not become ready: {last_error}", file=sys.stderr)
    sys.exit(1)
PY

python manage.py migrate --noinput

if [ "${SEED_DEMO_DATA:-0}" = "1" ]; then
    python manage.py seed_demo_data --count "${SEED_DEMO_COUNT:-50}" --offline
fi

exec "$@"
