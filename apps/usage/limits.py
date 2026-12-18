"""
Daily usage limits for the Claude-backed tools.

Two counters per day, both checked on every run:

- a site-wide limit (USAGE_DAILY_SITE_LIMIT), which caps what the site can
  spend on the Claude API in one day, whoever is using it;
- a per-session limit (USAGE_DAILY_SESSION_LIMIT), so one visitor cannot use
  up everyone's share. Clearing cookies resets it, which is why the site-wide
  limit is the real cost cap.

A limit of 0 or less turns that counter off.

Declare the cost at the call site and guard with the walrus operator:

    STREAM_COST = UsageCost(amount=1, description='ATS analysis')

    if resp := STREAM_COST.guard(request, limit_reached_response):
        return resp
"""
import hashlib
from dataclasses import dataclass
from typing import Callable

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.http import HttpResponse, StreamingHttpResponse
from django.utils import timezone

from apps.shared import i18n

from .models import DailyUsage

SITE_KEY = "site"

SESSION = "session"
SITE = "site"


def _session_key(request) -> str:
    if not request.session.session_key:
        request.session.save()
    digest = hashlib.sha256(request.session.session_key.encode()).hexdigest()[:32]
    return f"session:{digest}"


def _try_increment(day, key: str, amount: int, limit: int) -> bool:
    if limit <= 0:
        return True
    row, _ = DailyUsage.objects.get_or_create(day=day, key=key)
    updated = DailyUsage.objects.filter(pk=row.pk, count__lte=limit - amount).update(
        count=F('count') + amount
    )
    return updated == 1


def consume(request, amount: int = 1) -> str | None:
    """
    Record `amount` runs for this visitor and for the site.

    Returns None if both limits allow it (and counts the runs), or SESSION / SITE
    naming the limit that was reached (and counts nothing).
    """
    day = timezone.localdate()
    session_key = _session_key(request)
    with transaction.atomic():
        if not _try_increment(day, session_key, amount, settings.USAGE_DAILY_SESSION_LIMIT):
            return SESSION
        if not _try_increment(day, SITE_KEY, amount, settings.USAGE_DAILY_SITE_LIMIT):
            transaction.set_rollback(True)
            return SITE
    return None


def limit_message(request, reason: str) -> str:
    lang = request.session.get("lang", "en")
    if reason == SESSION:
        return i18n.get(lang, "usage_limit_session").format(
            limit=settings.USAGE_DAILY_SESSION_LIMIT
        )
    return i18n.get(lang, "usage_limit_site")


@dataclass(frozen=True)
class UsageCost:
    """
    Declares how many runs a call site uses.

    .amount and .description can be checked in tests without any DB access.
    """
    amount: int
    description: str

    def guard(
        self,
        request,
        on_exhausted: Callable[[str], HttpResponse | StreamingHttpResponse],
    ) -> HttpResponse | StreamingHttpResponse | None:
        """
        Count this run, or return on_exhausted(message) if a daily limit is reached.

        Returns None on success: the caller continues normally.
        """
        reason = consume(request, self.amount)
        if reason is None:
            return None
        return on_exhausted(limit_message(request, reason))
