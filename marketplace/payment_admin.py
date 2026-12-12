from django.contrib import admin, messages
from django.utils import timezone

from .models import Order, OrderEvent, SellerDebt, SellerPayout, WebhookEvent
from .payments import PaystackError, check_refund_status, refund_order


@admin.register(SellerPayout)
class SellerPayoutAdmin(admin.ModelAdmin):
    list_display = ("business_name", "user", "subaccount_code", "bank_name", "account_last4", "is_active", "terms_version")
    list_filter = ("is_active", "terms_version")
    search_fields = ("business_name", "user__username", "subaccount_code")


class OrderEventInline(admin.TabularInline):
    """The dated history of an order. Read-only, so it can't be edited after the fact."""

    model = OrderEvent
    extra = 0
    can_delete = False
    fields = ("created_at", "actor", "action", "note")
    readonly_fields = ("created_at", "actor", "action", "note")

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    """Payment records are view-only. Money moves only through the refund actions below."""

    list_display = (
        "reference", "listing_title", "buyer", "seller", "amount", "commission",
        "status", "fulfilment_status_display", "created_at",
    )
    list_filter = ("status", "refund_status")
    search_fields = ("reference", "buyer__username", "seller__username", "paystack_transaction_id")
    readonly_fields = [field.name for field in Order._meta.fields]
    inlines = [OrderEventInline]
    actions = ["refund_and_record_debt", "check_refund_status_action"]

    @admin.display(description="Fulfilment")
    def fulfilment_status_display(self, obj):
        return obj.fulfilment_label

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_refund_permission(self, request, obj=None):
        return request.user.is_staff

    @admin.action(
        description="Refund buyer in full and record seller debt (approved disputes only)",
        permissions=["refund"],
    )
    def refund_and_record_debt(self, request, queryset):
        done, errors = 0, []
        for order in queryset:
            try:
                refund_order(order, request.user)
            except (PaystackError, ValueError) as exc:
                errors.append(f"{order.reference}: {exc}")
                continue
            OrderEvent.objects.create(
                order=order,
                actor=request.user,
                action=OrderEvent.Action.REFUND_ISSUED,
                note="Refund requested through Paystack. Seller debt recorded.",
            )
            done += 1
        if done:
            self.message_user(request, f"{done} refund(s) requested. Seller debts recorded.", messages.SUCCESS)
        for error in errors:
            self.message_user(request, error, messages.ERROR)

    @admin.action(description="Check refund status with Paystack", permissions=["refund"])
    def check_refund_status_action(self, request, queryset):
        for order in queryset.exclude(refund_reference=""):
            previous = order.refund_status
            try:
                status = check_refund_status(order)
            except (PaystackError, ValueError) as exc:
                self.message_user(request, f"{order.reference}: {exc}", messages.ERROR)
                continue
            if status == "processed" and previous != "processed":
                OrderEvent.objects.create(
                    order=order,
                    actor=request.user,
                    action=OrderEvent.Action.REFUND_CONFIRMED,
                    note="Paystack confirmed the refund.",
                )
            self.message_user(request, f"{order.reference}: refund {status}.", messages.INFO)


@admin.register(SellerDebt)
class SellerDebtAdmin(admin.ModelAdmin):
    """Record a repayment here once the seller's bank transfer has arrived. Online sales resume
    once no debt is still owed."""

    list_display = ("seller", "order", "amount", "status", "created_at", "repaid_at")
    list_filter = ("status",)
    search_fields = ("seller__username", "order__reference")
    fields = ("seller", "order", "amount", "status", "repayment_reference", "recorded_by", "created_at", "repaid_at")
    readonly_fields = ("seller", "order", "amount", "recorded_by", "created_at", "repaid_at")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        if obj.status == SellerDebt.Status.REPAID and obj.repaid_at is None:
            obj.repaid_at = timezone.now()
        if obj.status == SellerDebt.Status.OWED:
            obj.repaid_at = None
        super().save_model(request, obj, form, change)


@admin.register(WebhookEvent)
class WebhookEventAdmin(admin.ModelAdmin):
    list_display = ("event_key", "event_type", "reference", "outcome", "received_at")
    search_fields = ("event_key", "reference", "outcome")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False