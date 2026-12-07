from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import Category, Listing, SellerPayout
from .payments import PaystackError

PASSWORD = "Pass12345!x"
BANKS = {"058": "GTBank", "044": "Access Bank"}


class PayoutSetupTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.seller = User.objects.create_user("seller", password=PASSWORD)
        self.client.login(username="seller", password=PASSWORD)
        self.list_banks = self._patch("list_banks", return_value=BANKS)
        self.resolve = self._patch("resolve_account", return_value="SELLER NAME")
        self.create = self._patch("create_subaccount", return_value="ACCT_new123")

    def _patch(self, name, **kwargs):
        patcher = patch(f"marketplace.payment_views.{name}", **kwargs)
        mock = patcher.start()
        self.addCleanup(patcher.stop)
        return mock

    def verify_data(self, **overrides):
        data = {"step": "verify", "bank_code": "058", "account_number": "0123456789"}
        data.update(overrides)
        return data

    def confirm_data(self, **overrides):
        data = {
            "step": "confirm",
            "bank_code": "058",
            "account_number": "0123456789",
            "confirm_name": "yes",
            "accept_terms": "yes",
        }
        data.update(overrides)
        return data

    def test_requires_login(self):
        self.client.logout()
        response = self.client.get(reverse("payout_setup"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response.url)

    def test_form_lists_banks(self):
        response = self.client.get(reverse("payout_setup"))
        self.assertContains(response, "GTBank")
        self.assertContains(response, "Access Bank")

    def test_verify_shows_the_name_paystack_returns_and_saves_nothing(self):
        response = self.client.post(reverse("payout_setup"), self.verify_data())
        self.assertContains(response, "SELLER NAME")
        self.resolve.assert_called_once_with("0123456789", "058")
        self.assertEqual(SellerPayout.objects.count(), 0)

    def test_rejects_account_number_that_is_not_ten_digits(self):
        self.client.post(reverse("payout_setup"), self.verify_data(account_number="12345"))
        self.resolve.assert_not_called()
        self.assertEqual(SellerPayout.objects.count(), 0)

    def test_rejects_a_bank_that_is_not_in_the_list(self):
        self.client.post(reverse("payout_setup"), self.verify_data(bank_code="999"))
        self.resolve.assert_not_called()
        self.assertEqual(SellerPayout.objects.count(), 0)

    def test_failed_account_check_shows_a_message(self):
        self.resolve.side_effect = PaystackError("down")
        response = self.client.post(reverse("payout_setup"), self.verify_data())
        self.assertContains(response, "could not verify this account")
        self.assertEqual(SellerPayout.objects.count(), 0)

    def test_confirm_creates_payout_and_keeps_only_the_last_four_digits(self):
        self.client.post(reverse("payout_setup"), self.confirm_data())
        self.create.assert_called_once_with("SELLER NAME", "058", "0123456789")
        payout = SellerPayout.objects.get(user=self.seller)
        self.assertEqual(payout.subaccount_code, "ACCT_new123")
        self.assertEqual(payout.bank_name, "GTBank")
        self.assertEqual(payout.account_last4, "6789")
        self.assertIsNotNone(payout.terms_accepted_at)
        for field in SellerPayout._meta.fields:
            self.assertNotIn("0123456789", str(getattr(payout, field.attname)))

    def test_confirm_checks_the_name_again_with_paystack(self):
        self.client.post(reverse("payout_setup"), self.confirm_data())
        self.resolve.assert_called_once_with("0123456789", "058")

    def test_confirm_requires_both_boxes(self):
        self.client.post(reverse("payout_setup"), self.confirm_data(accept_terms=""))
        self.create.assert_not_called()
        self.assertEqual(SellerPayout.objects.count(), 0)

    def test_paystack_failure_while_creating_saves_nothing(self):
        self.create.side_effect = PaystackError("down")
        self.client.post(reverse("payout_setup"), self.confirm_data())
        self.assertEqual(SellerPayout.objects.count(), 0)

    def test_seller_with_a_payout_sees_status_not_the_form(self):
        SellerPayout.objects.create(
            user=self.seller,
            business_name="SELLER NAME",
            subaccount_code="ACCT_existing",
            bank_name="GTBank",
            account_last4="6789",
        )
        response = self.client.get(reverse("payout_setup"))
        self.assertContains(response, "Online payments are set up")
        self.assertNotContains(response, 'name="bank_code"')


class SellerPagesTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.seller = User.objects.create_user("seller", password=PASSWORD)
        self.category = Category.objects.create(name="Phones", slug="phones")
        self.client.login(username="seller", password=PASSWORD)

    def make_product(self, **kwargs):
        data = dict(
            owner=self.seller,
            title="Old phone",
            listing_type=Listing.ListingType.PRODUCT,
            category=self.category,
            description="Works well",
            location="Zaria",
            state="kaduna",
            contact_phone="2348012345678",
            price="5000.00",
            condition="used",
            status=Listing.Status.ACTIVE,
        )
        data.update(kwargs)
        return Listing.objects.create(**data)

    def add_payout(self):
        return SellerPayout.objects.create(
            user=self.seller,
            business_name="Seller Shop",
            subaccount_code="ACCT_seller123",
            bank_name="GTBank",
            account_last4="1234",
        )

    def test_publish_page_invites_seller_to_get_paid_when_not_ready(self):
        response = self.client.get(reverse("add_listing"))
        self.assertContains(response, "Want buyers to pay online?")

    def test_publish_page_confirms_when_payout_is_active(self):
        self.add_payout()
        response = self.client.get(reverse("add_listing"))
        self.assertContains(response, "Online payment is on for your account.")

    def test_my_listings_says_not_set_up(self):
        response = self.client.get(reverse("my_listings"))
        self.assertContains(response, "Online payment: not set up")

    def test_my_listings_says_active_when_payout_exists(self):
        self.add_payout()
        response = self.client.get(reverse("my_listings"))
        self.assertContains(response, "Online payment: active")

    def test_product_without_condition_gets_a_hint(self):
        self.add_payout()
        self.make_product(condition="", price=None)
        response = self.client.get(reverse("my_listings"))
        self.assertContains(response, "Add a price and a condition to allow online payment.")

    def test_product_is_marked_buy_online_when_ready(self):
        self.add_payout()
        from django.utils import timezone
        from .models import SellerProfile
        SellerProfile.objects.create(user=self.seller, verified_at=timezone.now())
        self.make_product()
        response = self.client.get(reverse("my_listings"))
        self.assertContains(response, "Buy online: on.")

class HelpAndRulesTests(TestCase):
    def test_help_links_to_get_paid_online(self):
        response = self.client.get(reverse("help"))
        self.assertContains(response, reverse("payout_setup"))

    def test_rules_state_the_seller_commission(self):
        response = self.client.get(reverse("rules"))
        self.assertContains(response, "5% of each online sale")
        self.assertContains(response, "₦200")