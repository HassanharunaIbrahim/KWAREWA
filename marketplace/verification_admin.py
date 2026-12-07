from datetime import timedelta

from django.contrib import admin, messages
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html

from .models import SellerProfile, VerificationRequest

# Requests still waiting after this many days are closed and their files deleted.
EXPIRY_DAYS = 30


@admin.register(VerificationRequest)
class VerificationRequestAdmin(admin.ModelAdmin):
    """Staff review ID documents here. Decisions are made with the actions, so every decision
    is recorded and its file is deleted at the same time."""

    list_display = ("user", "id_type", "status", "submitted_at", "decided_at", "decided_by")
    list_filter = ("status", "id_type")
    search_fields = ("user__username",)
    fields = (
        "user", "id_type", "submitted_at", "document_link", "status",
        "rejection_reason", "decided_at", "decided_by", "document_deleted_at",
    )
    readonly_fields = (
        "user", "id_type", "submitted_at", "document_link", "status",
        "decided_at", "decided_by", "document_deleted_at",
    )
    actions = ["approve_selected", "reject_selected", "expire_old_requests"]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description="ID document (staff only)")
    def document_link(self, obj):
        if not obj.document:
            return "Deleted"
        url = reverse("verification_document", args=[obj.id])
        return format_html('<a href="{}" target="_blank" rel="noopener">Open document</a>', url)

    @admin.action(description="Approve: verify the seller and delete the ID file")
    def approve_selected(self, request, queryset):
        count = 0
        for record in queryset.filter(status=VerificationRequest.Status.SUBMITTED):
            SellerProfile.objects.update_or_create(
                user=record.user,
                defaults={
                    "verified_at": timezone.now(),
                    "verified_by": request.user,
                    "verification_note": f"Approved from verification request {record.id}",
                },
            )
            record.status = VerificationRequest.Status.VERIFIED
            record.decided_at = timezone.now()
            record.decided_by = request.user
            record.delete_document()
            record.save()
            count += 1
        self.message_user(request, f"{count} seller(s) verified. Their ID files were deleted.", messages.SUCCESS)

    @admin.action(description="Reject: delete the ID file (add the reason first)")
    def reject_selected(self, request, queryset):
        count = 0
        for record in queryset.filter(status=VerificationRequest.Status.SUBMITTED):
            record.status = VerificationRequest.Status.REJECTED
            record.rejection_reason = record.rejection_reason or "We could not match this ID. Please submit again."
            record.decided_at = timezone.now()
            record.decided_by = request.user
            record.delete_document()
            record.save()
            count += 1
        self.message_user(request, f"{count} request(s) rejected. Their ID files were deleted.", messages.WARNING)

    @admin.action(description="Close requests waiting over 30 days and delete their files")
    def expire_old_requests(self, request, queryset):
        cutoff = timezone.now() - timedelta(days=EXPIRY_DAYS)
        count = 0
        for record in queryset.filter(status=VerificationRequest.Status.SUBMITTED, submitted_at__lt=cutoff):
            record.status = VerificationRequest.Status.REJECTED
            record.rejection_reason = "This request expired. Please submit again."
            record.decided_at = timezone.now()
            record.decided_by = request.user
            record.delete_document()
            record.save()
            count += 1
        self.message_user(request, f"{count} expired request(s) closed.", messages.INFO)