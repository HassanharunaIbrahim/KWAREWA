from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.mail import send_mail
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .payments import cancel_stale_orders
from .models import Order, OrderEvent

PROBLEM_MIN_LENGTH = 10
PROBLEM_MAX_LENGTH = 1000


def _involved(user, order):
    """Only the buyer and the seller of an order can see it."""
    return user.is_authenticated and user.id in (order.buyer_id, order.seller_id)


def _order_for_update(request, reference):
    """Load and lock an order. Call this inside transaction.atomic(), so two clicks can't both succeed."""
    order = (
        Order.objects.select_for_update()
        .select_related("buyer", "seller")
        .filter(reference=reference)
        .first()
    )
    if order is None or not _involved(request.user, order):
        raise Http404
    return order


def _record(order, actor, action, note=""):
    OrderEvent.objects.create(order=order, actor=actor, action=action, note=note[:300])


def _notify(request, user, subject, body, order):
    """Email the user. Sends only once a mail service is configured; never breaks the page."""
    if not user.email:
        return
    link = request.build_absolute_uri(reverse("order_detail", args=[order.reference]))
    send_mail(
        subject,
        f"{body}\n\nOrder {order.reference}: {link}",
        settings.DEFAULT_FROM_EMAIL,
        [user.email],
        fail_silently=True,
    )


@login_required
def my_orders(request):
    cancel_stale_orders()
    orders = Order.objects.filter(buyer=request.user).select_related("seller")
    return render(request, "marketplace/my_orders.html", {"orders": orders})


@login_required
def sales(request):
    orders = Order.objects.filter(
        seller=request.user, status=Order.Status.PAID
    ).select_related("buyer")
    return render(request, "marketplace/sales.html", {"orders": orders})


@login_required
def order_detail(request, reference):
    order = get_object_or_404(
        Order.objects.select_related("buyer", "seller"), reference=reference
    )
    if not _involved(request.user, order):
        raise Http404
    return render(
        request,
        "marketplace/order_detail.html",
        {
            "order": order,
            "is_buyer": request.user.id == order.buyer_id,
            "is_seller": request.user.id == order.seller_id,
            "can_mark_delivered": order.can_mark_delivered(request.user),
            "can_confirm": order.can_confirm_receipt(request.user),
            "can_report": order.can_report_problem(request.user),
            "events": order.events.select_related("actor"),
        },
    )


@login_required
@require_POST
def mark_delivered(request, reference):
    with transaction.atomic():
        order = _order_for_update(request, reference)
        if not order.can_mark_delivered(request.user):
            messages.error(request, "This order cannot be marked as delivered.")
            return redirect("order_detail", reference=reference)
        order.delivered_at = timezone.now()
        order.save(update_fields=["delivered_at", "updated_at"])
        _record(order, request.user, OrderEvent.Action.DELIVERED)

    _notify(
        request,
        order.buyer,
        "Your KWAREWA order was marked as delivered",
        "The seller has marked your order as delivered. Please confirm receipt or report a "
        "problem within 24 hours.",
        order,
    )
    messages.success(request, "Marked as delivered. The buyer has 24 hours to confirm or report a problem.")
    return redirect("order_detail", reference=reference)


@login_required
@require_POST
def confirm_receipt(request, reference):
    with transaction.atomic():
        order = _order_for_update(request, reference)
        if not order.can_confirm_receipt(request.user):
            messages.error(request, "This order cannot be confirmed right now.")
            return redirect("order_detail", reference=reference)
        order.confirmed_at = timezone.now()
        order.save(update_fields=["confirmed_at", "updated_at"])
        _record(order, request.user, OrderEvent.Action.CONFIRMED)

    messages.success(request, "Thank you. Your receipt is confirmed.")
    return redirect("order_detail", reference=reference)


@login_required
@require_POST
def report_problem(request, reference):
    details = request.POST.get("details", "").strip()
    if not (PROBLEM_MIN_LENGTH <= len(details) <= PROBLEM_MAX_LENGTH):
        messages.error(
            request,
            f"Describe the problem in {PROBLEM_MIN_LENGTH} to {PROBLEM_MAX_LENGTH} characters.",
        )
        return redirect("order_detail", reference=reference)

    with transaction.atomic():
        order = _order_for_update(request, reference)
        if not order.can_report_problem(request.user):
            messages.error(request, "A problem can only be reported within 24 hours of delivery.")
            return redirect("order_detail", reference=reference)
        order.problem_reported_at = timezone.now()
        order.problem_details = details
        order.save(update_fields=["problem_reported_at", "problem_details", "updated_at"])
        _record(order, request.user, OrderEvent.Action.PROBLEM_REPORTED, details)

    _notify(
        request,
        order.seller,
        "A buyer reported a problem with a KWAREWA order",
        "A buyer has reported a problem with an order. Our team will review it. "
        "Please reply through KWAREWA with any evidence you have.",
        order,
    )
    messages.success(request, "Your problem has been reported. Our team will review the order.")
    return redirect("order_detail", reference=reference)