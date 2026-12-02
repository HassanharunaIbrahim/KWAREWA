from django.contrib import admin

from .models import Order, SellerPayout, WebhookEvent


@admin.register(SellerPayout)
class SellerPayoutAdmin(admin.ModelAdmin):
    list_display = ("business_name", "user", "subaccount_code", "bank_name", "account_last4", "is_active")
    list_filter = ("is_active",)
    search_fields = ("business_name", "user__username", "subaccount_code")


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    """Payment records are view-only. Changes come from Paystack, not from hand edits."""

    list_display = ("reference", "listing_title", "buyer", "seller", "amount", "commission", "status", "created_at")
    list_filter = ("status",)
    search_fields = ("reference", "buyer__username", "seller__username", "paystack_transaction_id")
    readonly_fields = [field.name for field in Order._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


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