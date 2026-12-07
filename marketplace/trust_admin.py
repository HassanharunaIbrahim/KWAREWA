from django import forms
from django.contrib import admin
from django.utils import timezone

from .models import SellerProfile


class SellerProfileForm(forms.ModelForm):
    is_verified = forms.BooleanField(
        required=False,
        label="Verified",
        help_text="Tick only after you have checked the seller's ID against their payout account name.",
    )

    class Meta:
        model = SellerProfile
        fields = ["user", "verification_note"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["is_verified"].initial = self.instance.is_verified


@admin.register(SellerProfile)
class SellerProfileAdmin(admin.ModelAdmin):
    """One form creates or updates a seller's verification. Do not record ID numbers in the note."""

    form = SellerProfileForm
    list_display = ("user", "is_verified", "verified_at", "verified_by")
    search_fields = ("user__username",)
    fields = ("user", "is_verified", "verification_note", "verified_at", "verified_by", "created_at")
    readonly_fields = ("verified_at", "verified_by", "created_at")

    def save_model(self, request, obj, form, change):
        ticked = form.cleaned_data.get("is_verified")
        if ticked and obj.verified_at is None:
            obj.verified_at = timezone.now()
            obj.verified_by = request.user
        elif not ticked:
            obj.verified_at = None
            obj.verified_by = None
        super().save_model(request, obj, form, change)