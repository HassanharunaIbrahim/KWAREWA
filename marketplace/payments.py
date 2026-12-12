"""Paystack integration: API calls, signature checks, seller payouts and applying verified payments."""

import hashlib
import hmac
import json
import secrets
import urllib.error
import urllib.parse
import urllib.request
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import Order, SellerDebt, WebhookEvent

PAYSTACK_BASE_URL = "https://api.paystack.co"
REQUEST_TIMEOUT_SECONDS = 15
USER_AGENT = "KWAREWA/1.0"


class PaystackError(Exception):
    """Paystack could not be reached, or refused the request."""


def new_reference():
    return f"KWR-{secrets.token_hex(12)}"


def commission_for(amount):
    """KWAREWA's commission on one sale: a percentage of the price, never less than the minimum,
    and never more than the price itself, so the seller can't end up with a negative amount."""
    percent = Decimal(str(settings.PAYSTACK_COMMISSION_PERCENT))
    minimum = Decimal(str(settings.PAYSTACK_MINIMUM_COMMISSION))
    percentage_amount = (amount * percent / Decimal("100")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    return min(max(percentage_amount, minimum), amount)


def _secret_key():
    key = settings.PAYSTACK_SECRET_KEY
    if not key:
        raise PaystackError("Online payment is not configured yet.")
    if settings.DEBUG and key.startswith("sk_live_"):
        raise ImproperlyConfigured("A live Paystack key must not be used while DEBUG is on.")
    return key


def _request(method, path, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        PAYSTACK_BASE_URL + path,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {_secret_key()}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise PaystackError(f"Paystack refused the request (HTTP {exc.code}).") from exc
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise PaystackError("Could not reach Paystack. Please try again.") from exc
    if not body.get("status"):
        raise PaystackError(body.get("message") or "Paystack request failed.")
    return body["data"]


def list_banks():
    """Nigerian banks that can receive settlements, as {bank code: bank name}."""
    banks = _request("GET", "/bank?country=nigeria&perPage=100")
    return {bank["code"]: bank["name"] for bank in banks if bank.get("code")}


def resolve_account(account_number, bank_code):
    """Ask Paystack for the name on a bank account, so the seller can confirm it is theirs."""
    query = urllib.parse.urlencode({"account_number": account_number, "bank_code": bank_code})
    return _request("GET", "/bank/resolve?" + query)["account_name"]


def create_subaccount(business_name, bank_code, account_number):
    """Create a Paystack subaccount for a seller. Returns its code (ACCT_...)."""
    payload = {
        "business_name": business_name,
        "settlement_bank": bank_code,
        "account_number": account_number,
        "percentage_charge": float(settings.PAYSTACK_COMMISSION_PERCENT),
    }
    return _request("POST", "/subaccount", payload)["subaccount_code"]


def initialize_transaction(order, email, callback_url):
    """Create a Paystack checkout for an order. Returns Paystack's data, including authorization_url."""
    payload = {
        "email": email,
        "amount": order.amount_kobo,
        "currency": order.currency,
        "reference": order.reference,
        "callback_url": callback_url,
        "subaccount": order.subaccount_code,
        "bearer": settings.PAYSTACK_FEE_BEARER,
        "metadata": {"order_id": order.id, "listing_id": order.listing_id},
    }
    if order.commission > 0:
        payload["transaction_charge"] = int(order.commission * 100)
    return _request("POST", "/transaction/initialize", payload)


def verify_transaction(reference):
    """Ask Paystack directly what happened to a transaction. Never trust the browser for this."""
    return _request("GET", "/transaction/verify/" + urllib.parse.quote(reference, safe=""))


def verify_signature(raw_body, signature):
    """Check the x-paystack-signature header: HMAC-SHA512 of the raw body, keyed with the secret key."""
    secret = settings.PAYSTACK_SECRET_KEY
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha512).hexdigest()
    return hmac.compare_digest(expected, signature)


def apply_verified_payment(reference, verified):
    """Mark an order paid only if Paystack's verified data matches it exactly. Returns an outcome."""
    with transaction.atomic():
        order = Order.objects.select_for_update().get(reference=reference)
        if order.status == Order.Status.PAID:
            return "already paid"
        if verified.get("status") != "success":
            return "not successful"
        if verified.get("reference") != order.reference:
            return "reference mismatch"
        if verified.get("currency") != order.currency:
            return "currency mismatch"
        if verified.get("amount") != order.amount_kobo:
            return "amount mismatch"
        order.status = Order.Status.PAID
        order.paystack_transaction_id = verified.get("id")
        order.paid_at = timezone.now()
        order.save(update_fields=["status", "paystack_transaction_id", "paid_at", "updated_at"])
        return "paid"


def record_webhook_payment(event_key, event_type, reference, verified):
    """Record a webhook event once and apply its payment, in a single transaction. Returns an outcome."""
    with transaction.atomic():
        try:
            with transaction.atomic():
                WebhookEvent.objects.create(
                    event_key=event_key, event_type=event_type, reference=reference
                )
        except IntegrityError:
            return "duplicate event"
        try:
            outcome = apply_verified_payment(reference, verified)
        except Order.DoesNotExist:
            outcome = "unknown reference"
        WebhookEvent.objects.filter(event_key=event_key).update(outcome=outcome)
    return outcome

# Unpaid orders older than this are cancelled, so they don't block the buyer or clutter their list.
STALE_ORDER_AGE_MINUTES = 30


def cancel_stale_orders():
    """Cancel orders that were never paid within the time limit. Returns how many were cancelled.

    A payment Paystack confirms later still counts: apply_verified_payment() marks a cancelled
    order as paid when the money was taken, so no buyer loses a payment because they were slow.
    """
    from datetime import timedelta

    cutoff = timezone.now() - timedelta(minutes=STALE_ORDER_AGE_MINUTES)
    return Order.objects.filter(
        status=Order.Status.PENDING, created_at__lt=cutoff
    ).update(status=Order.Status.CANCELLED, updated_at=timezone.now())

REFUND_PROCESSED = "processed"


def refund_order(order, actor):
    """Refund a paid online sale in full, then record what the seller owes KWAREWA.

    Paystack is called first. If it refuses, nothing is recorded. Each refund has a unique reference, so a
    repeated attempt is refused by Paystack rather than refunding the buyer twice. The seller owes the sale
    amount minus KWAREWA's commission. After repayment, KWAREWA is left even, and the seller carries the
    Paystack fee they already paid.
    """
    if order.status != Order.Status.PAID:
        raise ValueError("Only paid orders can be refunded.")
    if order.refund_reference:
        raise ValueError("This order has already been refunded.")
    if order.paystack_transaction_id is None:
        raise ValueError("This order has no Paystack transaction to refund.")

    reference = f"RF-{order.reference}"
    _request(
        "POST",
        "/refund",
        {
            "transaction": order.paystack_transaction_id,
            "amount": order.amount_kobo,
            "reference": reference,
            "merchant_note": f"Refund for {order.reference} approved by {actor.username}",
        },
    )

    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        locked.refund_reference = reference
        locked.refund_status = "pending"
        locked.save(update_fields=["refund_reference", "refund_status", "updated_at"])
        SellerDebt.objects.create(
            seller=locked.seller,
            order=locked,
            amount=locked.amount - locked.commission,
            recorded_by=actor,
        )
    return locked


def check_refund_status(order):
    """Ask Paystack for the current status of a refund and store it. Returns the stored status."""
    if not order.refund_reference:
        raise ValueError("This order has no refund to check.")
    data = _request("GET", "/refund/" + urllib.parse.quote(order.refund_reference, safe=""))
    status = str(data.get("status", "")).lower()
    if status == REFUND_PROCESSED:
        order.refund_status = REFUND_PROCESSED
        order.refunded_at = timezone.now()
    elif status == "failed":
        order.refund_status = "failed"
    else:
        order.refund_status = "pending"
    order.save(update_fields=["refund_status", "refunded_at", "updated_at"])
    return order.refund_status