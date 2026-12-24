"""PostgreSQL row-lock concurrency tests.

SQLite serialises writes at the database level, so these races can only be
exercised against PostgreSQL. They are skipped on SQLite test runs.
"""

import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

from django.contrib.auth.models import User
from django.db import close_old_connections, connection
from django.test import Client, TransactionTestCase, override_settings

from .lifecycle import InvalidTransition, transition_report
from .models import Profile, Report, StatusEvent, Vote


@unittest.skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL row locks")
@override_settings(GEMINI_API_KEY="")
class PostgresConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.citizen = User.objects.create_user("pg_cit", "pgc@e.com", "Pass12345")
        self.voter = User.objects.create_user("pg_voter", "pgv@e.com", "Pass12345")
        self.admin = User.objects.create_user("pg_admin", "pga@e.com", "Pass12345", is_staff=True)
        Profile.objects.update_or_create(user=self.admin, defaults={"role": "admin", "state": "UP"})
        self.report = Report.objects.create(
            citizen=self.citizen,
            title="Pothole outside gate",
            description="A deep pothole outside the school gate",
            category="road",
            state="UP",
            latitude=26.85,
            longitude=80.95,
        )

    def test_simultaneous_transitions_only_one_succeeds(self):
        barrier = threading.Barrier(2)

        def worker(_):
            close_old_connections()
            try:
                report = Report.objects.get(pk=self.report.pk)
                actor = User.objects.get(pk=self.admin.pk)
                profile = Profile.objects.get(user=actor)
                barrier.wait(timeout=10)
                try:
                    transition_report(report, "assigned", actor, profile, note="race")
                    return "ok"
                except InvalidTransition:
                    return "invalid"
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(worker, range(2)))

        self.assertEqual(sorted(outcomes), ["invalid", "ok"])
        self.assertEqual(StatusEvent.objects.filter(report=self.report).count(), 1)
        self.report.refresh_from_db()
        self.assertEqual(self.report.status, "assigned")

    def test_simultaneous_vote_toggles_settle_cleanly(self):
        clients = []
        for _ in range(2):
            client = Client()
            self.assertTrue(client.login(username="pg_voter", password="Pass12345"))
            clients.append(client)
        barrier = threading.Barrier(2)

        def worker(client):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                response = client.post(f"/reports/{self.report.id}/vote/")
                return response.status_code
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(worker, clients))

        self.assertEqual(statuses, [302, 302])
        self.assertEqual(Vote.objects.filter(report=self.report, user=self.voter).count(), 0)
