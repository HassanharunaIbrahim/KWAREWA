import os
import shutil
import tempfile
from decimal import Decimal
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import (
    Category,
    Listing,
    SellerPayout,
    SellerProfile,
    VerificationRequest,
)

PASSWORD = "Pass12345!x"
TEMP_PRIVATE = tempfile.mkdtemp()
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 100


def upload(name="id.png", content=PNG):
    return SimpleUploadedFile(name, content, content_type="application/octet-stream")


@override_settings(PRIVATE_MEDIA_ROOT=TEMP_PRIVATE)
class VerificationTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEMP_PRIVATE, ignore_errors=True)

    def setUp(self):
        User = get_user_model()
        self.seller = User.objects.create_user("seller", password=PASSWORD)
        self.buyer = User.objects.create_user("buyer", password=PASSWORD, email="b@example.com")
        self.staff = User.objects.create_superuser("staffer", "staff@example.com", PASSWORD)
        self.category = Category.objects.create(name="Phones", slug="phones-verify")

    def submit(self, username="seller", **overrides):
        data = {"id_type": "nin", "document": upload(), "confirm_name": "yes"}
        data.update(overrides)
        self.client.login(username=username, password=PASSWORD)
        return self.client.post(reverse("get_verified"), data)

    def only_request(self):
        return VerificationRequest.objects.get(user=self.seller)

    def file_path(self, record):
        return os.path.join(TEMP_PRIVATE, record.document.name)

    # Upload

    def test_valid_upload_is_stored_privately(self):
        self.submit()
        record = self.only_request()
        self.assertEqual(record.status, VerificationRequest.Status.SUBMITTED)
        self.assertTrue(os.path.exists(self.file_path(record)))

    def test_wrong_extension_is_refused(self):
        self.submit(document=upload("virus.exe", PNG))
        self.assertFalse(VerificationRequest.objects.exists())

    def test_fake_image_is_refused(self):
        self.submit(document=upload("id.png", b"this is not an image"))
        self.assertFalse(VerificationRequest.objects.exists())

    def test_file_over_five_megabytes_is_refused(self):
        self.submit(document=upload("id.png", PNG + b"0" * (5 * 1024 * 1024)))
        self.assertFalse(VerificationRequest.objects.exists())

    def test_name_confirmation_is_required(self):
        self.submit(confirm_name="")
        self.assertFalse(VerificationRequest.objects.exists())

    def test_second_request_is_refused_while_waiting(self):
        self.submit()
        self.submit()
        self.assertEqual(VerificationRequest.objects.count(), 1)

    # Access

    def test_seller_cannot_open_their_own_document(self):
        self.submit()
        record = self.only_request()
        self.client.login(username="seller", password=PASSWORD)
        response = self.client.get(reverse("verification_document", args=[record.id]))
        self.assertEqual(response.status_code, 404)

    def test_staff_can_open_the_document(self):
        self.submit()
        record = self.only_request()
        self.client.login(username="staffer", password=PASSWORD)
        response = self.client.get(reverse("verification_document", args=[record.id]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), PNG)

    def test_document_page_is_not_shown_on_seller_profile(self):
        self.submit()
        response = self.client.get(reverse("seller_profile", args=["seller"]))
        self.assertNotContains(response, "verification")

    # Staff decisions

    def review(self, action, record):
        self.client.login(username="staffer", password=PASSWORD)
        return self.client.post(
            reverse("admin:marketplace_verificationrequest_changelist"),
            {"action": action, "_selected_action": [record.id]},
        )

    def test_approve_verifies_seller_and_deletes_the_file(self):
        self.submit()
        record = self.only_request()
        path = self.file_path(record)
        self.review("approve_selected", record)
        record.refresh_from_db()
        self.assertEqual(record.status, VerificationRequest.Status.VERIFIED)
        self.assertTrue(SellerProfile.objects.get(user=self.seller).is_verified)
        self.assertFalse(os.path.exists(path))
        self.assertIsNotNone(record.document_deleted_at)

    def test_reject_deletes_the_file_and_keeps_no_verification(self):
        self.submit()
        record = self.only_request()
        path = self.file_path(record)
        self.review("reject_selected", record)
        record.refresh_from_db()
        self.assertEqual(record.status, VerificationRequest.Status.REJECTED)
        self.assertFalse(SellerProfile.objects.filter(user=self.seller, verified_at__isnull=False).exists())
        self.assertFalse(os.path.exists(path))

    def test_expired_requests_are_closed_and_deleted(self):
        self.submit()
        record = self.only_request()
        path = self.file_path(record)
        VerificationRequest.objects.filter(pk=record.pk).update(
            submitted_at=timezone.now() - timedelta(days=31)
        )
        self.review("expire_old_requests", record)
        record.refresh_from_db()
        self.assertEqual(record.status, VerificationRequest.Status.REJECTED)
        self.assertFalse(os.path.exists(path))

    # Buying depends on verification

    def test_buy_needs_both_a_payout_and_verification(self):
        SellerPayout.objects.create(
            user=self.seller,
            business_name="Shop",
            subaccount_code="ACCT_gate1",
            bank_name="Bank",
            account_last4="1234",
        )
        listing = Listing.objects.create(
            owner=self.seller,
            title="Gate phone",
            listing_type=Listing.ListingType.PRODUCT,
            category=self.category,
            description="Works well",
            location="Zaria",
            state="kaduna",
            contact_phone="2348012345678",
            price=Decimal("5000"),
            condition="used",
            status=Listing.Status.ACTIVE,
        )
        self.assertFalse(listing.can_buy_online)
        SellerProfile.objects.create(user=self.seller, verified_at=timezone.now())
        self.assertTrue(listing.can_buy_online)