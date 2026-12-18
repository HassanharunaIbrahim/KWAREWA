
import hashlib
import hmac
import ipaddress
from datetime import timedelta

from django.conf import settings
from django.db.models import F
from django.utils import timezone

from .models import AISearchRateLimit


AI_SEARCH_LIMIT = 5
AI_SEARCH_WINDOW_SECONDS = 60


def get_client_ip(request):
    """
    Get the client IP from the appropriate source.

    Local development and tests use REMOTE_ADDR.
    Production on PythonAnywhere uses HTTP_X_REAL_IP.
    """
    if settings.DEBUG or getattr(settings, "TESTING", False):
        address = request.META.get("REMOTE_ADDR", "")
    else:
        address = request.META.get("HTTP_X_REAL_IP", "")

    try:
        return str(ipaddress.ip_address(address.strip()))
    except (ValueError, AttributeError):
        return None


def hash_ip_address(ip_address):
    """Create a keyed SHA-256 hash without storing the original IP."""
    secret = settings.SECRET_KEY.encode("utf-8")
    address = ip_address.strip().encode("utf-8")

    return hmac.new(
        secret,
        address,
        hashlib.sha256,
    ).hexdigest()


def consume_ai_search_slot(ip_address):
    """
    Allow five requests per IP address in a rolling 60-second window.

    Returns True when allowed and False when the limit is reached.
    Database errors deliberately propagate to the caller.
    """
    if not ip_address:
        return False

    now = timezone.now()
    cutoff = now - timedelta(seconds=AI_SEARCH_WINDOW_SECONDS)
    ip_hash = hash_ip_address(ip_address)

    record, created = AISearchRateLimit.objects.get_or_create(
        ip_hash=ip_hash,
        defaults={
            "window_start": now,
            "request_count": 1,
        },
    )

    if created:
        return True

    # Reset an expired window.
    reset = AISearchRateLimit.objects.filter(
        ip_hash=ip_hash,
        window_start__lte=cutoff,
    ).update(
        window_start=now,
        request_count=1,
    )

    if reset:
        return True

    # Only increment if the limit has not already been reached.
    # The database performs this conditional update atomically.
    updated = AISearchRateLimit.objects.filter(
        ip_hash=ip_hash,
        window_start__gt=cutoff,
        request_count__lt=AI_SEARCH_LIMIT,
    ).update(
        request_count=F("request_count") + 1,
    )

    return updated == 1

AI_SEARCH_DAILY_LIMIT = 300
DAILY_KEY = "site-wide-daily"


def consume_daily_ai_search_slot():
    """Allow up to AI_SEARCH_DAILY_LIMIT searches across all visitors in one calendar day.

    Returns True when allowed and False when the daily total is reached.
    """
    today_start = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)

    record, created = AISearchRateLimit.objects.get_or_create(
        ip_hash=DAILY_KEY,
        defaults={"window_start": today_start, "request_count": 1},
    )
    if created:
        return True

    # New day: reset the counter.
    if record.window_start < today_start:
        updated = AISearchRateLimit.objects.filter(
            ip_hash=DAILY_KEY,
            window_start__lt=today_start,
        ).update(window_start=today_start, request_count=1)
        return bool(updated)

    updated = AISearchRateLimit.objects.filter(
        ip_hash=DAILY_KEY,
        window_start__gte=today_start,
        request_count__lt=AI_SEARCH_DAILY_LIMIT,
    ).update(request_count=F("request_count") + 1)

    return updated == 1