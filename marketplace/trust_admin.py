from django.contrib import admin
from django.utils import timezone

from .models import SellerProfile


@admin.register(SellerProfile)
class SellerProfileAdmin(admin.ModelAdmin):
    """Verification is granted here, after staff check the seller's ID against their payout account name.
    Do not record ID numbers in the note."""

    list_display = ("user", "is_verified", "verified_at", "verified_by")
    search_fields = ("user__username",)
    fields = ("user", "verification_note", "verified_at", "verified_by", "created_at")
    readonly_fields = ("verified_at", "verified_by", "created_at")
    actions = ["mark_verified", "remove_verification"]

    @admin.action(description="Mark as verified (after checking the seller's ID)")
    def mark_verified(self, request, queryset):
        count = queryset.update(verified_at=timezone.now(), verified_by=request.user)
        self.message_user(request, f"{count} seller(s) marked as verified.")

    @admin.action(description="Remove verification")
    def remove_verification(self, request, queryset):
        count = queryset.update(verified_at=None, verified_by=None)
        self.message_user(request, f"Verification removed from {count} seller(s).")