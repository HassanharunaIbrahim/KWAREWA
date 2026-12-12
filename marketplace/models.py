from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models import Avg, Count, F, Q
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.utils import timezone

phone_validator = RegexValidator(
    regex=r"^\d{10,15}$",
    message="Digits only, with country code and no + sign, e.g. 2348012345678.",
)

# Maximum photos per listing. Used by the form and the views.
MAX_PHOTOS_PER_LISTING = 5

# Current seller terms. When the terms change, raise this value. Every seller must then accept them again.
CURRENT_TERMS_VERSION = "2026-12-12"

class NigerianState(models.TextChoices):
    ABIA = "abia", "Abia"
    ADAMAWA = "adamawa", "Adamawa"
    AKWA_IBOM = "akwa-ibom", "Akwa Ibom"
    ANAMBRA = "anambra", "Anambra"
    BAUCHI = "bauchi", "Bauchi"
    BAYELSA = "bayelsa", "Bayelsa"
    BENUE = "benue", "Benue"
    BORNO = "borno", "Borno"
    CROSS_RIVER = "cross-river", "Cross River"
    DELTA = "delta", "Delta"
    EBONYI = "ebonyi", "Ebonyi"
    EDO = "edo", "Edo"
    EKITI = "ekiti", "Ekiti"
    ENUGU = "enugu", "Enugu"
    FCT = "fct", "FCT (Abuja)"
    GOMBE = "gombe", "Gombe"
    IMO = "imo", "Imo"
    JIGAWA = "jigawa", "Jigawa"
    KADUNA = "kaduna", "Kaduna"
    KANO = "kano", "Kano"
    KATSINA = "katsina", "Katsina"
    KEBBI = "kebbi", "Kebbi"
    KOGI = "kogi", "Kogi"
    KWARA = "kwara", "Kwara"
    LAGOS = "lagos", "Lagos"
    NASARAWA = "nasarawa", "Nasarawa"
    NIGER = "niger", "Niger"
    OGUN = "ogun", "Ogun"
    ONDO = "ondo", "Ondo"
    OSUN = "osun", "Osun"
    OYO = "oyo", "Oyo"
    PLATEAU = "plateau", "Plateau"
    RIVERS = "rivers", "Rivers"
    SOKOTO = "sokoto", "Sokoto"
    TARABA = "taraba", "Taraba"
    YOBE = "yobe", "Yobe"
    ZAMFARA = "zamfara", "Zamfara"


class Category(models.Model):
    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(unique=True)
    online_payment_allowed = models.BooleanField(
        default=True,
        help_text="Untick for categories such as rentals, where items must not be paid for online.",
    )

    class Meta:
        verbose_name_plural = "categories"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Listing(models.Model):
    class ListingType(models.TextChoices):
        SERVICE = "service", "Service"
        PRODUCT = "product", "Product"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending review"
        ACTIVE = "active", "Active"
        CLOSED = "closed", "Closed / sold"

    class Condition(models.TextChoices):
        NEW = "new", "New"
        USED = "used", "Used"

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="listings",
    )
    title = models.CharField(max_length=200)
    listing_type = models.CharField(max_length=10, choices=ListingType.choices)
    category = models.ForeignKey(
        Category, on_delete=models.PROTECT, related_name="listings"
    )
    description = models.TextField()
    price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
    )
    state = models.CharField(
        max_length=20, choices=NigerianState.choices, db_index=True
    )
    location = models.CharField(max_length=150, db_index=True)
    contact_phone = models.CharField(max_length=20, validators=[phone_validator])
    contact_whatsapp = models.CharField(
        max_length=20, blank=True, validators=[phone_validator]
    )
    condition = models.CharField(
        max_length=10, choices=Condition.choices, blank=True, default=""
    )
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.PENDING
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["listing_type", "status"])]

    def __str__(self):
        return self.title

    @property
    def can_buy_online(self):
        """The one rule for online payment. The buy button, the buy action and the listing
        pages all use this, so they can never disagree."""
        if self.status != self.Status.ACTIVE:
            return False
        if self.listing_type != self.ListingType.PRODUCT:
            return False
        if not self.condition or not self.price:
            return False
        if self.price > settings.PAYSTACK_MAX_ONLINE_PRICE:
            return False
        if not self.category.online_payment_allowed:
            return False
        payout_ready = SellerPayout.objects.filter(
            user_id=self.owner_id, is_active=True, terms_version=CURRENT_TERMS_VERSION
        ).exists()
        verified = SellerProfile.objects.filter(user_id=self.owner_id, verified_at__isnull=False).exists()
        no_debt = not SellerDebt.objects.filter(
            seller_id=self.owner_id, status=SellerDebt.Status.OWED
        ).exists()
        return payout_ready and verified and no_debt


class ListingImage(models.Model):
    listing = models.ForeignKey(
        Listing, on_delete=models.CASCADE, related_name="images"
    )
    image = models.ImageField(upload_to="listings/%Y/%m/")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Image for {self.listing.title}"


class Report(models.Model):
    class Reason(models.TextChoices):
        SCAM = "scam", "Scam or fraud"
        FAKE = "fake", "Fake or misleading listing"
        PROHIBITED = "prohibited", "Prohibited item or service"
        DUPLICATE = "duplicate", "Duplicate listing"
        OTHER = "other", "Other"

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        REVIEWED = "reviewed", "Reviewed"
        DISMISSED = "dismissed", "Dismissed"

    listing = models.ForeignKey(
        Listing, on_delete=models.CASCADE, related_name="reports"
    )
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="listing_reports",
    )
    reason = models.CharField(max_length=20, choices=Reason.choices)
    details = models.TextField(blank=True, max_length=1000)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.OPEN
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["listing", "reporter"],
                name="one_report_per_user_per_listing",
            )
        ]

    def __str__(self):
        return f"{self.get_reason_display()} - {self.listing.title}"


class ContactMessage(models.Model):
    class Topic(models.TextChoices):
        QUESTION = "question", "Question"
        APPEAL = "appeal", "Appeal a decision about my listing"
        BUG = "bug", "Problem with the site"
        OTHER = "other", "Other"

    class Status(models.TextChoices):
        NEW = "new", "New"
        ANSWERED = "answered", "Answered"
        CLOSED = "closed", "Closed"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="contact_messages",
    )
    name = models.CharField(max_length=100)
    reply_contact = models.CharField(
        max_length=150,
        help_text="Where we can reply: an email address or a WhatsApp number.",
    )
    topic = models.CharField(max_length=20, choices=Topic.choices)
    message = models.TextField(max_length=2000)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.NEW
    )
    admin_note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_topic_display()} from {self.name}"


class Rating(models.Model):
    """One user's star rating (1 to 5) and comment for one seller."""

    rater = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="ratings_given",
    )
    rated_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="ratings_received",
    )
    stars = models.PositiveSmallIntegerField(
        choices=[(i, f"{i} star" + ("s" if i > 1 else "")) for i in range(1, 6)],
        validators=[MinValueValidator(1), MaxValueValidator(5)],
    )
    comment = models.TextField(blank=True, max_length=1000)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["rater", "rated_user"],
                name="one_rating_per_user_per_seller",
            ),
            models.CheckConstraint(
                condition=~Q(rater=F("rated_user")),
                name="no_self_rating",
            ),
        ]

    def __str__(self):
        return f"{self.rater} rated {self.rated_user}: {self.stars}"


def seller_rating_summary(user):
    """Average stars (one decimal, or None) and number of ratings for a seller."""
    data = Rating.objects.filter(rated_user=user).aggregate(
        average=Avg("stars"), count=Count("id")
    )
    average = data["average"]
    return {
        "average": round(average, 1) if average else None,
        "count": data["count"],
    }


class Favorite(models.Model):
    """A listing that a user has saved to look at later."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="favorites",
    )
    listing = models.ForeignKey(
        Listing, on_delete=models.CASCADE, related_name="favorited_by"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "listing"],
                name="one_favorite_per_user_per_listing",
            )
        ]

    def __str__(self):
        return f"{self.user} saved {self.listing.title}"


class SellerPayout(models.Model):
    """A seller's Paystack subaccount. Only the bank name and last four digits are kept."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="payout_account",
    )
    business_name = models.CharField(max_length=150)
    subaccount_code = models.CharField(
        max_length=64,
        unique=True,
        validators=[RegexValidator(r"^ACCT_[A-Za-z0-9]+$", "Must look like ACCT_xxxxxxxx.")],
    )
    bank_name = models.CharField(max_length=100)
    account_last4 = models.CharField(max_length=4)
    is_active = models.BooleanField(default=True)
    terms_accepted_at = models.DateTimeField(null=True, blank=True)
    terms_version = models.CharField(max_length=20, default=CURRENT_TERMS_VERSION)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.business_name} ({self.subaccount_code})"


class Order(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Awaiting payment"
        PAID = "paid", "Paid"
        FAILED = "failed", "Payment failed"
        CANCELLED = "cancelled", "Cancelled"

    # How long the buyer has to confirm receipt or report a problem after delivery.
    DELIVERY_WINDOW = timedelta(hours=24)

    reference = models.CharField(max_length=64, unique=True)
    buyer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="orders_bought",
    )
    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="orders_sold",
    )
    listing = models.ForeignKey(
        Listing,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="orders",
    )
    # Snapshots: the order keeps the price and title it was created with.
    listing_title = models.CharField(max_length=200)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    commission = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"))
    currency = models.CharField(max_length=3, default="NGN")
    subaccount_code = models.CharField(max_length=64)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    paystack_transaction_id = models.BigIntegerField(null=True, blank=True, unique=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    # Fulfilment: set by the seller and the buyer after payment.
    delivered_at = models.DateTimeField(null=True, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    problem_reported_at = models.DateTimeField(null=True, blank=True)
    problem_details = models.TextField(blank=True, max_length=1000)
    refund_reference = models.CharField(max_length=64, blank=True)
    refund_status = models.CharField(max_length=12, blank=True, default="")
    refunded_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.reference} ({self.get_status_display()})"

    @property
    def amount_kobo(self):
        return int(self.amount * 100)

    @property
    def is_paid(self):
        return self.status == self.Status.PAID

    @property
    def delivery_deadline(self):
        if self.delivered_at is None:
            return None
        return self.delivered_at + self.DELIVERY_WINDOW

    @property
    def in_confirmation_window(self):
        return (
            self.is_paid
            and self.delivered_at is not None
            and self.confirmed_at is None
            and self.problem_reported_at is None
            and timezone.now() <= self.delivery_deadline
        )

    def can_mark_delivered(self, user):
        return (
            user.id == self.seller_id
            and self.is_paid
            and self.delivered_at is None
        )

    def can_confirm_receipt(self, user):
        return (
            user.id == self.buyer_id
            and self.is_paid
            and self.delivered_at is not None
            and self.confirmed_at is None
            and self.problem_reported_at is None
        )

    def can_report_problem(self, user):
        return (
            user.id == self.buyer_id
            and self.in_confirmation_window
        )

    @property
    def fulfilment_label(self):
        if self.refund_status == "processed":
            return "Refunded"
        if self.refund_reference:
            return "Refund pending"
        if not self.is_paid:
            return self.get_status_display()
        if self.problem_reported_at:
            return "Problem reported"
        if self.confirmed_at:
            return "Completed: receipt confirmed"
        if self.delivered_at is None:
            return "Awaiting delivery"
        if self.in_confirmation_window:
            return "Delivered: buyer to confirm"
        return "Completed"


class OrderEvent(models.Model):
    """A dated record of each step in an order. Used to review disputes."""

    class Action(models.TextChoices):
        DELIVERED = "delivered", "Marked as delivered"
        CONFIRMED = "confirmed", "Receipt confirmed"
        PROBLEM_REPORTED = "problem_reported", "Problem reported"
        REFUND_ISSUED = "refund_issued", "Refund issued"
        REFUND_CONFIRMED = "refund_confirmed", "Refund confirmed by Paystack"

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="events")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="order_events",
    )
    action = models.CharField(max_length=30, choices=Action.choices)
    note = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return f"{self.order.reference}: {self.get_action_display()}"


class WebhookEvent(models.Model):
    """A record of each payment webhook we processed. Stores no customer details."""

    event_key = models.CharField(max_length=200, unique=True)
    event_type = models.CharField(max_length=60)
    reference = models.CharField(max_length=64, blank=True)
    outcome = models.CharField(max_length=200, blank=True)
    received_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.event_type} {self.reference}: {self.outcome}"


@receiver(post_delete, sender=ListingImage)
def delete_image_file(sender, instance, **kwargs):
    """Delete the photo file from disk when its database row is deleted."""
    if instance.image:
        instance.image.delete(save=False)

class SellerProfile(models.Model):
    """Trust information about a seller. Staff set the verification after checking identity.
    No ID numbers or documents are stored here."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="seller_profile",
    )
    verified_at = models.DateTimeField(null=True, blank=True)
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sellers_verified",
    )
    verification_note = models.CharField(
        max_length=200,
        blank=True,
        help_text="Internal only. For example: 'Name matched NIN slip and payout account, 7 Dec 2026'. Never write ID numbers here.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["user__username"]

    def __str__(self):
        return f"Seller profile: {self.user.username}"

    @property
    def is_verified(self):
        return self.verified_at is not None


def seller_completed_orders(user):
    """Orders a seller has completed: paid, and either the buyer confirmed receipt, or the
    24-hour window passed with no problem reported. Problems are never counted as completed."""
    window_start = timezone.now() - Order.DELIVERY_WINDOW
    return (
        Order.objects.filter(seller=user, status=Order.Status.PAID)
        .filter(
            Q(confirmed_at__isnull=False)
            | Q(delivered_at__lt=window_start, problem_reported_at__isnull=True)
        )
        .count()
    )

import os  # noqa: E402

from django.core.files.storage import FileSystemStorage  # noqa: E402


class PrivateStorage(FileSystemStorage):
    """Storage for identity documents. It reads the location from settings each time, and the folder
    sits outside the public media path, so files can't be reached by a web address."""

    @property
    def base_location(self):
        return str(settings.PRIVATE_MEDIA_ROOT)

    @property
    def location(self):
        return os.path.abspath(self.base_location)


private_storage = PrivateStorage()


class VerificationRequest(models.Model):
    """A seller's request to be verified. The ID file is kept only until a decision is made."""

    class IdType(models.TextChoices):
        NIN = "nin", "NIN slip"
        DRIVERS_LICENCE = "drivers_licence", "Driver's licence"
        VOTERS_CARD = "voters_card", "Voter's card"
        PASSPORT = "passport", "International passport"

    class Status(models.TextChoices):
        SUBMITTED = "submitted", "Waiting for review"
        VERIFIED = "verified", "Verified"
        REJECTED = "rejected", "Rejected"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="verification_requests",
    )
    id_type = models.CharField(max_length=20, choices=IdType.choices)
    document = models.FileField(
        upload_to="verification/%Y/%m/", storage=private_storage, blank=True
    )
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.SUBMITTED, db_index=True
    )
    rejection_reason = models.CharField(max_length=300, blank=True)
    submitted_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="verification_decisions",
    )
    document_deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-submitted_at"]

    def __str__(self):
        return f"{self.user.username}: {self.get_status_display()}"

    def delete_document(self):
        """Delete the ID file from disk and keep only the date it was deleted."""
        if self.document:
            self.document.delete(save=False)
        self.document = ""
        self.document_deleted_at = timezone.now()

class SellerDebt(models.Model):
    """Money a seller owes KWAREWA after an online sale was refunded. Online sales pause until it is repaid."""

    class Status(models.TextChoices):
        OWED = "owed", "Owed"
        REPAID = "repaid", "Repaid"

    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="debts",
    )
    order = models.OneToOneField(
        Order, on_delete=models.PROTECT, related_name="seller_debt"
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.OWED, db_index=True
    )
    repayment_reference = models.CharField(
        max_length=100,
        blank=True,
        help_text="The bank transfer reference. Never enter an account number here.",
    )
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="debts_recorded",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    repaid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.seller.username} owes ₦{self.amount} ({self.get_status_display()})"