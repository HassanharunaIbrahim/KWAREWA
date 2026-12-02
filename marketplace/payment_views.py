import json
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .models import Listing, Order, SellerPayout, WebhookEvent
from .payments import (
    PaystackError,
    apply_verified_payment,
    commission_for,
    initialize_transaction,
    new_reference,
    record_webhook_payment,
    verify_signature,
    verify_transaction,
)

# A buyer can have this many unpaid orders in the last hour.
MAX_PENDING_ORDERS = 3
PENDING_WINDOW = timedelta(hours=1)


@login_required
@require_POST
def buy_listing(request, listing_id):
    listing = get_object_or_404(Listing, id=listing_id, status=Listing.Status.ACTIVE)
    back = redirect("listing_detail", listing_id=listing.id)

    if listing.owner_id == request.user.id:
        messages.error(request, "You cannot buy your own listing.")
        return back
    if (
        listing.listing_type != Listing.ListingType.PRODUCT
        or not listing.condition
        or not listing.price
    ):
        messages.error(
            request,
            "Online payment is available for products that have a price and a condition (New or Used).",
        )
        return back
    if not request.user.email:
        messages.error(request, "Add an email address to your account before paying online.")
        return back

    payout = SellerPayout.objects.filter(user_id=listing.owner_id, is_active=True).first()
    if payout is None:
        messages.error(request, "This seller is not set up for online payment yet.")
        return back

    recent_pending = Order.objects.filter(
        buyer=request.user,
        status=Order.Status.PENDING,
        created_at__gte=timezone.now() - PENDING_WINDOW,
    ).count()
    if recent_pending >= MAX_PENDING_ORDERS:
        messages.error(
            request,
            "You have several unpaid orders. Finish them or wait before starting another.",
        )
        return back

    # The price is read from the database here. The browser's form values are never used.
    order = Order.objects.create(
        reference=new_reference(),
        buyer=request.user,
        seller=listing.owner,
        listing=listing,
        listing_title=listing.title,
        amount=listing.price,
        commission=commission_for(listing.price),
        subaccount_code=payout.subaccount_code,
    )

    callback_url = request.build_absolute_uri(reverse("payment_callback"))
    try:
        started = initialize_transaction(order, email=request.user.email, callback_url=callback_url)
    except PaystackError as exc:
        order.status = Order.Status.FAILED
        order.save(update_fields=["status", "updated_at"])
        messages.error(request, f"Could not start payment. {exc}")
        return back

    return redirect(started["authorization_url"])


@login_required
def payment_callback(request):
    """Where Paystack sends the buyer after checkout. Only the buyer can see the order."""
    reference = request.GET.get("reference", "")
    order = get_object_or_404(Order, reference=reference, buyer=request.user)

    if order.status == Order.Status.PENDING:
        try:
            verified = verify_transaction(order.reference)
        except PaystackError:
            verified = None  # Stay pending. The webhook or a later refresh will confirm it.
        if verified is not None:
            apply_verified_payment(order.reference, verified)
            order.refresh_from_db()

    return render(request, "marketplace/payment_status.html", {"order": order})


@csrf_exempt
@require_POST
def paystack_webhook(request):
    """Paystack calls this URL. The signature must match before anything else happens."""
    if not verify_signature(request.body, request.headers.get("x-paystack-signature", "")):
        return HttpResponse(status=400)

    try:
        payload = json.loads(request.body)
    except ValueError:
        return HttpResponse(status=400)
    if not isinstance(payload, dict):
        return HttpResponse(status=400)
    if payload.get("event") != "charge.success":
        return HttpResponse(status=200)  # Other events are acknowledged and ignored.

    data = payload.get("data") or {}
    reference = str(data.get("reference") or "")
    transaction_id = data.get("id")
    if not reference or transaction_id is None:
        return HttpResponse(status=400)

    event_key = f"charge.success:{transaction_id}"
    if WebhookEvent.objects.filter(event_key=event_key).exists():
        return HttpResponse(status=200)

    try:
        verified = verify_transaction(reference)
    except PaystackError:
        # A non-200 response tells Paystack to retry the webhook later.
        return HttpResponse(status=500)

    record_webhook_payment(event_key, "charge.success", reference, verified)
    return HttpResponse(status=200)