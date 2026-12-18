"""Test helpers for code guarded by usage limits."""
from django.conf import settings
from django.utils import timezone

from .limits import SITE_KEY
from .models import DailyUsage


def site_runs_today() -> int:
    row = DailyUsage.objects.filter(day=timezone.localdate(), key=SITE_KEY).first()
    return row.count if row else 0


class SiteLimitReachedMixin:
    """
    Mixin for TestCase classes that test guarded views once today's
    site-wide limit has been used up.
    """

    def setUp(self):
        super().setUp()
        DailyUsage.objects.create(
            day=timezone.localdate(),
            key=SITE_KEY,
            count=settings.USAGE_DAILY_SITE_LIMIT,
        )
