from django.conf import settings
from django.db.models import Sum

from .models import CURRENT_TERMS_VERSION, SellerDebt


def seller_context(request):
    """Values every page can use: current seller terms, commission, the seller's refund balance,
    and whether the AI search box should be shown."""
    values = {
        "current_terms_version": CURRENT_TERMS_VERSION,
        "commission_percent": settings.PAYSTACK_COMMISSION_PERCENT,
        "minimum_commission": settings.PAYSTACK_MINIMUM_COMMISSION,
        # The AI box shows only when it is switched on and a key is set.
        "ai_search_enabled": bool(settings.AI_SEARCH_ENABLED and settings.OPENAI_API_KEY),
    }
    if request.user.is_authenticated:
        owed = (
            SellerDebt.objects.filter(seller=request.user, status=SellerDebt.Status.OWED)
            .aggregate(total=Sum("amount"))["total"]
            or 0
        )
        values["seller_owed"] = owed
    return values