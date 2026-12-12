import json
import re
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .models import CURRENT_TERMS_VERSION, Listing, Order, SellerPayout, WebhookEvent
from .payments import (
    PaystackError,
    apply_verified_payment,
    cancel_stale_orders,
    commission_for,
    create_subaccount,
    initialize_transaction,
    list_banks,
    new_reference,
    record_webhook_payment,
    resolve_account,
    verify_signature,
    verify_transaction,
)

# A buyer can have this many unpaid orders at the same time.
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
    if not listing.can_buy_online:
        messages.error(
            request,
            "This listing cannot be paid for online. Online payment is for products with a price and "
            "a condition (New or Used), up to the current limit, and not in rental categories.",
        )
        return back
    if not request.user.email:
        messages.error(request, "Add an email address to your account before paying online.")
        return back

    payout = SellerPayout.objects.filter(user_id=listing.owner_id, is_active=True).first()
    if payout is None:
        messages.error(request, "This seller is not set up for online payment yet.")
        return back

    # Cancel old unpaid orders first, so they don't count against this buyer.
    cancel_stale_orders()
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

    # A cancelled order is checked too, because the buyer may have paid after the time limit.
    if order.status in (Order.Status.PENDING, Order.Status.CANCELLED):
        try:
            verified = verify_transaction(order.reference)
        except PaystackError:
            verified = None  # Stay as it is. The webhook or a later refresh will confirm it.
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


ACCOUNT_NUMBER_PATTERN = re.compile(r"\d{10}")


@login_required
def payout_setup(request):
    """Seller page: connect a bank account so buyers can pay for this seller's products online.

    Two steps. "verify" asks Paystack for the account name and shows it. "confirm" asks Paystack
    again, so the name stored is the one Paystack returns, never the one the browser sends.
    Only the bank name, the last four digits and the subaccount code are saved.
    """
    existing = SellerPayout.objects.filter(user=request.user).first()
    if existing is not None:
        return render(request, "marketplace/payout_setup.html", {"payout": existing})

    try:
        banks = list_banks()
    except PaystackError:
        banks = {}
        messages.error(request, "The list of banks is unavailable right now. Please try again shortly.")

    context = {
        "payout": None,
        "banks": sorted(banks.items(), key=lambda item: item[1]),
        "commission_percent": settings.PAYSTACK_COMMISSION_PERCENT,
        "minimum_commission": settings.PAYSTACK_MINIMUM_COMMISSION,
        "step": "enter",
        "bank_code": "",
        "account_number": "",
        "account_name": "",
    }

    def page(**updates):
        context.update(updates)
        return render(request, "marketplace/payout_setup.html", context)

    if request.method != "POST":
        return page()

    bank_code = request.POST.get("bank_code", "").strip()
    account_number = request.POST.get("account_number", "").strip()
    step = request.POST.get("step", "")
    context.update(bank_code=bank_code, account_number=account_number)

    if bank_code not in banks:
        messages.error(request, "Choose your bank from the list.")
        return page()
    if not ACCOUNT_NUMBER_PATTERN.fullmatch(account_number):
        messages.error(request, "Enter your 10-digit account number, with digits only.")
        return page()

    try:
        account_name = resolve_account(account_number, bank_code)
    except PaystackError:
        messages.error(
            request,
            "Paystack could not verify this account right now. Check the bank and number, then try again.",
        )
        return page()

    if step == "verify":
        return page(step="confirm", account_name=account_name)
    if step != "confirm":
        messages.error(request, "Something went wrong. Please start again.")
        return page()

    if not (request.POST.get("confirm_name") and request.POST.get("accept_terms")):
        messages.error(request, "Tick both boxes to turn on online payments.")
        return page(step="confirm", account_name=account_name)

    try:
        subaccount_code = create_subaccount(account_name[:150], bank_code, account_number)
    except PaystackError:
        messages.error(request, "We could not set up your payout account right now. Please try again shortly.")
        return page(step="confirm", account_name=account_name)

    try:
        with transaction.atomic():
            SellerPayout.objects.create(
                user=request.user,
                business_name=account_name[:150],
                subaccount_code=subaccount_code,
                bank_name=banks[bank_code][:100],
                account_last4=account_number[-4:],
                terms_accepted_at=timezone.now(),
                terms_version=CURRENT_TERMS_VERSION,
            )
    except IntegrityError:
        messages.info(request, "Your payout account is already set up.")
        return redirect("payout_setup")

    messages.success(request, "Online payments are now set up. Buyers can pay for your products through Paystack.")
    return redirect("payout_setup")

@login_required
@require_POST
def accept_terms(request):
    """A seller accepts the current seller terms. Until they do, online sales stay paused."""
    payout = get_object_or_404(SellerPayout, user=request.user)
    if not request.POST.get("accept_terms"):
        messages.error(request, "Tick the box to accept the updated seller terms.")
        return redirect("payout_setup")
    payout.terms_version = CURRENT_TERMS_VERSION
    payout.terms_accepted_at = timezone.now()
    payout.save(update_fields=["terms_version", "terms_accepted_at"])
    messages.success(request, "Thank you. You can sell online again, once any refund balance is repaid.")
    return redirect("payout_setup")