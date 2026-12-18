import datetime
import uuid
from unittest.mock import patch

from django.contrib.sessions.backends.db import SessionStore
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings

import apps.analyzer.views as analyzer_views
from apps.analyzer.tests.fakes import FakeClaudeService
from apps.usage.limits import SESSION, SITE, SITE_KEY, UsageCost, consume
from apps.usage.models import DailyUsage
from apps.usage.testing import site_runs_today


def _request(lang=None):
    request = RequestFactory().get("/")
    request.session = SessionStore()
    if lang:
        request.session["lang"] = lang
    return request


def _session_rows():
    return DailyUsage.objects.exclude(key=SITE_KEY)


@override_settings(USAGE_DAILY_SITE_LIMIT=10, USAGE_DAILY_SESSION_LIMIT=3)
class ConsumeTests(TestCase):

    def test_counts_site_and_session(self):
        self.assertIsNone(consume(_request()))
        self.assertEqual(site_runs_today(), 1)
        self.assertEqual(_session_rows().get().count, 1)

    def test_session_limit_blocks_and_counts_nothing(self):
        request = _request()
        for _ in range(3):
            self.assertIsNone(consume(request))
        self.assertEqual(consume(request), SESSION)
        self.assertEqual(site_runs_today(), 3)
        self.assertEqual(_session_rows().get().count, 3)

    def test_sessions_are_counted_separately(self):
        first, second = _request(), _request()
        for _ in range(3):
            consume(first)
        self.assertIsNone(consume(second))
        self.assertEqual(_session_rows().count(), 2)

    def test_site_limit_is_shared_across_sessions(self):
        for _ in range(10):
            self.assertIsNone(consume(_request()))
        self.assertEqual(consume(_request()), SITE)
        self.assertEqual(site_runs_today(), 10)

    def test_site_limit_rolls_back_session_count(self):
        DailyUsage.objects.create(day=datetime.date.today(), key=SITE_KEY, count=10)
        request = _request()
        with patch("apps.usage.limits.timezone.localdate", return_value=datetime.date.today()):
            self.assertEqual(consume(request), SITE)
        self.assertFalse(_session_rows().filter(count__gt=0).exists())

    def test_amount_larger_than_what_is_left_is_refused(self):
        request = _request()
        consume(request, amount=2)
        self.assertEqual(consume(request, amount=2), SESSION)
        self.assertIsNone(consume(request, amount=1))

    def test_counters_reset_the_next_day(self):
        request = _request()
        today = datetime.date(2026, 12, 18)
        with patch("apps.usage.limits.timezone.localdate", return_value=today):
            for _ in range(3):
                consume(request)
            self.assertEqual(consume(request), SESSION)
        with patch("apps.usage.limits.timezone.localdate", return_value=today + datetime.timedelta(days=1)):
            self.assertIsNone(consume(request))

    def test_stores_a_hash_not_the_session_id(self):
        request = _request()
        consume(request)
        key = _session_rows().get().key
        self.assertTrue(key.startswith("session:"))
        self.assertNotIn(request.session.session_key, key)

    @override_settings(USAGE_DAILY_SITE_LIMIT=0, USAGE_DAILY_SESSION_LIMIT=0)
    def test_zero_turns_limits_off(self):
        request = _request()
        for _ in range(20):
            self.assertIsNone(consume(request))
        self.assertFalse(DailyUsage.objects.exists())


@override_settings(USAGE_DAILY_SITE_LIMIT=10, USAGE_DAILY_SESSION_LIMIT=1)
class GuardTests(TestCase):
    COST = UsageCost(amount=1, description="test")

    def test_returns_none_when_allowed(self):
        self.assertIsNone(self.COST.guard(_request(), lambda message: HttpResponse(message)))

    def test_session_message_names_the_limit(self):
        request = _request()
        self.COST.guard(request, HttpResponse)
        response = self.COST.guard(request, HttpResponse)
        self.assertIn(b"1 free runs", response.content)

    def test_message_follows_the_session_language(self):
        request = _request(lang="es")
        self.COST.guard(request, HttpResponse)
        response = self.COST.guard(request, HttpResponse)
        self.assertIn("Vuelve mañana", response.content.decode())

    @override_settings(USAGE_DAILY_SITE_LIMIT=1, USAGE_DAILY_SESSION_LIMIT=5)
    def test_site_message(self):
        self.COST.guard(_request(), HttpResponse)
        response = self.COST.guard(_request(), HttpResponse)
        self.assertIn(b"today's usage limit", response.content)


@override_settings(USAGE_DAILY_SITE_LIMIT=40, USAGE_DAILY_SESSION_LIMIT=2)
class AnonymousVisitorLimitTests(TestCase):
    """End to end through a real view: no login, limit per browser session."""

    def _stream(self):
        key = str(uuid.uuid4())
        session = self.client.session
        session[key] = {"resume_text": "r", "jd_text": "j"}
        session.save()
        with patch.object(analyzer_views, "get_service", return_value=FakeClaudeService("ok")):
            response = self.client.get(f"/analyzer/analyze/stream/?key={key}")
            return b"".join(response.streaming_content).decode()

    def test_anonymous_visitor_can_run_until_the_session_limit(self):
        self.assertNotIn("usage-limit-error", self._stream())
        self.assertNotIn("usage-limit-error", self._stream())
        third = self._stream()
        self.assertIn("usage-limit-error", third)
        self.assertIn("2 free runs", third)
