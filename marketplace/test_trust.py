from datetime import timedelta
from decimal import Decimal

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Category, Listing, Order, SellerProfile, seller_completed_orders

PASSWORD = "Pass12345!x"


class TrustTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.seller = User.objects.create_user("trusted", password=PASSWORD)
        self.buyer = User.objects.create_user("shopper", password=PASSWORD, email="shopper@example.com")
        self.category = Category.objects.create(name="Phones", slug="phones-trust")
        self.listing = Listing.objects.create(
            owner=self.seller,
            title="Trust phone",
            listing_type=Listing.ListingType.SERVICE,
            category=self.category,
            description="A listing",
            location="Zaria",
            state="kaduna",
            contact_phone="2348012345678",
            status=Listing.Status.ACTIVE,
        )

    def make_order(self, status=Order.Status.PAID, **kwargs):
        data = dict(
            reference=f"KWR-trust-{Order.objects.count() + 1}",
            buyer=self.buyer,
            seller=self.seller,
            listing=None,
            listing_title="Item",
            amount=Decimal("5000"),
            commission=Decimal("250"),
            subaccount_code="ACCT_trust",
            status=status,
        )
        data.update(kwargs)
        return Order.objects.create(**data)

    def verify(self):
        return SellerProfile.objects.create(user=self.seller, verified_at=timezone.now())

    # Verification badge

    def test_unverified_seller_has_no_badge(self):
        response = self.client.get(reverse("seller_profile", args=["trusted"]))
        self.assertNotContains(response, "Verified seller")

    def test_verified_seller_shows_badge_on_profile(self):
        self.verify()
        response = self.client.get(reverse("seller_profile", args=["trusted"]))
        self.assertContains(response, "Verified seller")

    def test_badge_shows_on_listing_card_and_detail_page(self):
        self.verify()
        self.assertContains(self.client.get(reverse("home")), "Verified seller")
        detail = self.client.get(reverse("listing_detail", args=[self.listing.id]))
        self.assertContains(detail, "Verified seller")

    def test_profile_without_verification_record_is_not_verified(self):
        self.assertFalse(SellerProfile.objects.create(user=self.seller).is_verified)

    def test_verification_admin_is_registered(self):
        self.assertIn(SellerProfile, admin.site._registry)

    # Completed sales

    def test_confirmed_order_counts_as_completed(self):
        self.make_order(delivered_at=timezone.now(), confirmed_at=timezone.now())
        self.assertEqual(seller_completed_orders(self.seller), 1)

    def test_order_past_window_without_problem_counts(self):
        self.make_order(delivered_at=timezone.now() - timedelta(hours=25))
        self.assertEqual(seller_completed_orders(self.seller), 1)

    def test_order_inside_window_does_not_count(self):
        self.make_order(delivered_at=timezone.now() - timedelta(hours=2))
        self.assertEqual(seller_completed_orders(self.seller), 0)

    def test_order_with_problem_does_not_count(self):
        self.make_order(
            delivered_at=timezone.now() - timedelta(hours=25),
            problem_reported_at=timezone.now(),
            problem_details="Broken on arrival",
        )
        self.assertEqual(seller_completed_orders(self.seller), 0)

    def test_unpaid_order_does_not_count(self):
        self.make_order(status=Order.Status.PENDING, delivered_at=timezone.now() - timedelta(hours=25))
        self.assertEqual(seller_completed_orders(self.seller), 0)

    def test_profile_shows_completed_sales_but_never_problem_details(self):
        self.make_order(delivered_at=timezone.now(), confirmed_at=timezone.now())
        self.make_order(
            delivered_at=timezone.now(),
            problem_reported_at=timezone.now(),
            problem_details="Broken on arrival",
        )
        response = self.client.get(reverse("seller_profile", args=["trusted"]))
        self.assertContains(response, "1 completed sale")
        self.assertNotContains(response, "Broken on arrival")

    def test_admin_can_verify_a_seller_from_one_form(self):
        boss = get_user_model().objects.create_superuser("boss", "boss@example.com", PASSWORD)
        self.client.login(username="boss", password=PASSWORD)
        self.client.post(
            reverse("admin:marketplace_sellerprofile_add"),
            {
                "user": self.seller.id,
                "is_verified": "on",
                "verification_note": "Name matched ID and payout account",
            },
        )
        profile = SellerProfile.objects.get(user=self.seller)
        self.assertTrue(profile.is_verified)
        self.assertEqual(profile.verified_by, boss)

    def test_admin_can_remove_verification(self):
        boss = get_user_model().objects.create_superuser("boss2", "boss2@example.com", PASSWORD)
        profile = self.verify()
        profile.verified_by = boss
        profile.save()
        self.client.login(username="boss2", password=PASSWORD)
        self.client.post(
            reverse("admin:marketplace_sellerprofile_change", args=[profile.id]),
            {"user": self.seller.id, "verification_note": ""},
        )
        profile.refresh_from_db()
        self.assertFalse(profile.is_verified)

    def test_admin_can_verify_a_seller_from_one_form(self):
        boss = get_user_model().objects.create_superuser("boss", "boss@example.com", PASSWORD)
        self.client.login(username="boss", password=PASSWORD)
        self.client.post(
            reverse("admin:marketplace_sellerprofile_add"),
            {
                "user": self.seller.id,
                "is_verified": "on",
                "verification_note": "Name matched ID and payout account",
            },
        )
        profile = SellerProfile.objects.get(user=self.seller)
        self.assertTrue(profile.is_verified)
        self.assertEqual(profile.verified_by, boss)

    def test_admin_can_remove_verification(self):
        boss = get_user_model().objects.create_superuser("boss2", "boss2@example.com", PASSWORD)
        profile = self.verify()
        profile.verified_by = boss
        profile.save()
        self.client.login(username="boss2", password=PASSWORD)
        self.client.post(
            reverse("admin:marketplace_sellerprofile_change", args=[profile.id]),
            {"user": self.seller.id, "verification_note": ""},
        )
        profile.refresh_from_db()
        self.assertFalse(profile.is_verified)