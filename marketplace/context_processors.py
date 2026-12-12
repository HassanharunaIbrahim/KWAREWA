from django.conf import settings
from django.db.models import Sum

from .models import CURRENT_TERMS_VERSION, SellerDebt


def seller_context(request):
    """Values every page can use: the current seller terms, the commission, and any amount a seller owes."""
    values = {
        "current_terms_version": CURRENT_TERMS_VERSION,
        "commission_percent": settings.PAYSTACK_COMMISSION_PERCENT,
        "minimum_commission": settings.PAYSTACK_MINIMUM_COMMISSION,
    }
    if request.user.is_authenticated:
        owed = (
            SellerDebt.objects.filter(seller=request.user, status=SellerDebt.Status.OWED)
            .aggregate(total=Sum("amount"))["total"]
            or 0
        )
        values["seller_owed"] = owed
    return values