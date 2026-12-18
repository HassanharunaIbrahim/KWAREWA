import logging
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.db import DatabaseError
from django.shortcuts import redirect
from django.views.decorators.http import require_POST

from marketplace.models import Category, NigerianState

from .rate_limit import consume_ai_search_slot, get_client_ip
from .services import (
    SearchConfigurationError,
    SearchInterpretationError,
    interpret_search_request,
)


logger = logging.getLogger(__name__)

MAX_SEARCH_LENGTH = 300
MAX_PRICE = Decimal("9999999999.99")


@require_POST
def ai_search(request):
    # The search is off unless it is switched on in settings. Nothing is sent to OpenAI while it is off.
    if not settings.AI_SEARCH_ENABLED:
        messages.error(
            request,
            "AI search is not available right now. Please use the normal search."
        )
        return redirect("home")

    user_text = request.POST.get("message", "").strip()

    if not user_text:
        messages.error(request, "Please enter something to search for.")
        return redirect("home")

    if len(user_text) > MAX_SEARCH_LENGTH:
        messages.error(
            request,
            "Your search is too long. Please use 300 characters or fewer."
        )
        return redirect("home")

    # Identify the visitor using the appropriate trusted IP source.
    client_ip = get_client_ip(request)

    if not client_ip:
        messages.error(
            request,
            "We could not verify your connection. Please use normal search."
        )
        return redirect("home")

    # Enforce the AI request limit before contacting OpenAI.
    try:
        allowed = consume_ai_search_slot(client_ip)

    except DatabaseError:
        logger.exception("KWAREWA AI rate-limit database error.")
        messages.error(
            request,
            "AI search is temporarily unavailable. Please try again later."
        )
        return redirect("home")

    if not allowed:
        messages.error(
            request,
            "You have reached the AI search limit. Please try again in a minute."
        )
        return redirect("home")

    # Interpret the user's English or Hausa request.
    try:
        intent = interpret_search_request(user_text)

    except SearchConfigurationError:
        messages.error(
            request,
            "The AI search is not configured yet. Please use normal search."
        )
        return redirect("home")

    except SearchInterpretationError:
        messages.error(
            request,
            "We could not understand your search. Please try again."
        )
        return redirect("home")

    filters = {}

    query = intent.query.strip()[:120]
    if query:
        filters["q"] = query

    if intent.listing_type in ("product", "service"):
        filters["type"] = intent.listing_type

    if intent.category:
        category = Category.objects.filter(
            name__iexact=intent.category
        ).first()

        if category:
            filters["category"] = category.slug

    if intent.state in NigerianState.values:
        filters["state"] = intent.state

    if intent.location:
        location = intent.location.strip()[:100]
        if location:
            filters["location"] = location

    try:
        minimum = (
            Decimal(str(intent.min_price))
            if intent.min_price is not None
            else None
        )
        maximum = (
            Decimal(str(intent.max_price))
            if intent.max_price is not None
            else None
        )

        if minimum is not None and (
            not minimum.is_finite()
            or minimum < 0
            or minimum > MAX_PRICE
        ):
            minimum = None

        if maximum is not None and (
            not maximum.is_finite()
            or maximum < 0
            or maximum > MAX_PRICE
        ):
            maximum = None

        if (
            minimum is not None
            and maximum is not None
            and minimum > maximum
        ):
            minimum = None
            maximum = None

        if minimum is not None:
            filters["min_price"] = str(minimum)

        if maximum is not None:
            filters["max_price"] = str(maximum)

    except (InvalidOperation, ValueError, TypeError):
        pass

    if intent.condition in ("new", "used"):
        filters["condition"] = intent.condition

    allowed_sorts = {
        "newest",
        "oldest",
        "price_low",
        "price_high",
    }

    if intent.sort in allowed_sorts:
        filters["sort"] = intent.sort

    search_url = f"/?{urlencode(filters)}" if filters else "/"

    messages.success(
        request,
        "AI understood your search. Here are the matching marketplace results."
    )

    return redirect(search_url)