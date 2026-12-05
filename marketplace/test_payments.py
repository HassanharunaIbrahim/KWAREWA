import hashlib
import hmac
import json
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Category, Listing, Order, SellerPayout, WebhookEvent
from .payments import PaystackError

PASSWORD = "Pass12345!x"
SECRET = "sk_test_unit_tests_only"


@override_settings(
    PAYSTACK_SECRET_KEY=SECRET,
    PAYSTACK_COMMISSION_PERCENT=Decimal("5"),
    PAYSTACK_MINIMUM_COMMISSION=Decimal("200"),
    PAYSTACK_FEE_BEARER="subaccount",
)
class PaymentTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.seller = User.objects.create_user("seller", password=PASSWORD, email="seller@example.com")
        cls.buyer = User.objects.create_user("buyer", password=PASSWORD, email="buyer@example.com")
        cls.category = Category.objects.create(name="Phones", slug="phones")
        cls.payout = SellerPayout.objects.create(
            user=cls.seller,
            business_name="Seller Shop",
            subaccount_code="ACCT_test123",
            bank_name="Test Bank",
            account_last4="1234",
        )

    def product(self, **kwargs):
        data = dict(
            owner=self.seller,
            title="Used phone",
            listing_type=Listing.ListingType.PRODUCT,
            category=self.category,
            description="Works well",
            location="Zaria",
            state="kaduna",
            contact_phone="2348012345678",
            price=Decimal("1000.00"),
            condition="used",
            status=Listing.Status.ACTIVE,
        )
        data.update(kwargs)
        return Listing.objects.create(**data)

    def make_order(self, listing=None):
        listing = listing or self.product()
        return Order.objects.create(
            reference=f"KWR-test-{Order.objects.count()}",
            buyer=self.buyer,
            seller=self.seller,
            listing=listing,
            listing_title=listing.title,
            amount=listing.price,
            commission=Decimal("50.00"),
            subaccount_code="ACCT_test123",
        )

    def verified(self, order, **overrides):
        data = {
            "status": "success",
            "id": 555,
            "reference": order.reference,
            "amount": order.amount_kobo,
            "currency": "NGN",
        }
        data.update(overrides)
        return data

    def webhook(self, reference, signature=None):
        body = json.dumps(
            {"event": "charge.success", "data": {"id": 555, "reference": reference}}
        ).encode()
        if signature is None:
            signature = hmac.new(SECRET.encode(), body, hashlib.sha512).hexdigest()
        return self.client.post(
            reverse("paystack_webhook"),
            data=body,
            content_type="application/json",
            HTTP_X_PAYSTACK_SIGNATURE=signature,
        )

    # Buying

    def test_buy_requires_login(self):
        response = self.client.post(reverse("buy_listing", args=[self.product().id]))
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response.url)
        self.assertEqual(Order.objects.count(), 0)

    def test_buy_refuses_service_listing(self):
        listing = self.product(listing_type=Listing.ListingType.SERVICE, condition="")
        self.client.login(username="buyer", password=PASSWORD)
        self.client.post(reverse("buy_listing", args=[listing.id]))
        self.assertEqual(Order.objects.count(), 0)

    def test_buy_refuses_own_listing(self):
        self.client.login(username="seller", password=PASSWORD)
        self.client.post(reverse("buy_listing", args=[self.product().id]))
        self.assertEqual(Order.objects.count(), 0)

    def test_buy_refuses_seller_without_payout(self):
        self.payout.is_active = False
        self.payout.save()
        self.client.login(username="buyer", password=PASSWORD)
        self.client.post(reverse("buy_listing", args=[self.product().id]))
        self.assertEqual(Order.objects.count(), 0)

    @patch("marketplace.payment_views.initialize_transaction")
    def test_buy_creates_pending_order_and_redirects_to_paystack(self, initialize):
        initialize.return_value = {"authorization_url": "https://checkout.paystack.com/abc"}
        self.client.login(username="buyer", password=PASSWORD)
        response = self.client.post(reverse("buy_listing", args=[self.product().id]))
        self.assertRedirects(
            response, "https://checkout.paystack.com/abc", fetch_redirect_response=False
        )
        order = Order.objects.get()
        self.assertEqual(order.status, Order.Status.PENDING)
        self.assertEqual(order.amount, Decimal("1000.00"))
        self.assertEqual(order.commission, Decimal("200.00"))
        self.assertEqual(order.subaccount_code, "ACCT_test123")

    @patch("marketplace.payment_views.initialize_transaction")
    def test_paystack_failure_marks_order_failed(self, initialize):
        initialize.side_effect = PaystackError("Paystack is down")
        self.client.login(username="buyer", password=PASSWORD)
        self.client.post(reverse("buy_listing", args=[self.product().id]))
        self.assertEqual(Order.objects.get().status, Order.Status.FAILED)

    # Webhook

    def test_bad_signature_is_rejected(self):
        order = self.make_order()
        response = self.webhook(order.reference, signature="not-a-real-signature")
        self.assertEqual(response.status_code, 400)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PENDING)

    @patch("marketplace.payment_views.verify_transaction")
    def test_valid_webhook_marks_order_paid(self, verify):
        order = self.make_order()
        verify.return_value = self.verified(order)
        response = self.webhook(order.reference)
        self.assertEqual(response.status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PAID)
        self.assertEqual(order.paystack_transaction_id, 555)
        self.assertIsNotNone(order.paid_at)

    @patch("marketplace.payment_views.verify_transaction")
    def test_duplicate_webhook_is_processed_once(self, verify):
        order = self.make_order()
        verify.return_value = self.verified(order)
        self.webhook(order.reference)
        self.webhook(order.reference)
        self.assertEqual(verify.call_count, 1)
        self.assertEqual(WebhookEvent.objects.count(), 1)

    @patch("marketplace.payment_views.verify_transaction")
    def test_amount_mismatch_is_not_marked_paid(self, verify):
        order = self.make_order()
        verify.return_value = self.verified(order, amount=1)
        response = self.webhook(order.reference)
        self.assertEqual(response.status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PENDING)
        self.assertEqual(WebhookEvent.objects.get().outcome, "amount mismatch")

    @patch("marketplace.payment_views.verify_transaction")
    def test_unknown_reference_is_recorded_but_not_applied(self, verify):
        verify.return_value = {
            "status": "success", "id": 555, "reference": "KWR-missing",
            "amount": 100000, "currency": "NGN",
        }
        response = self.webhook("KWR-missing")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(WebhookEvent.objects.get().outcome, "unknown reference")

    @patch("marketplace.payment_views.verify_transaction")
    def test_webhook_is_retried_after_paystack_outage(self, verify):
        order = self.make_order()
        verify.side_effect = PaystackError("Paystack is down")
        self.assertEqual(self.webhook(order.reference).status_code, 500)
        self.assertEqual(WebhookEvent.objects.count(), 0)

        verify.side_effect = None
        verify.return_value = self.verified(order)
        self.assertEqual(self.webhook(order.reference).status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PAID)

    # Buyer callback

    @patch("marketplace.payment_views.verify_transaction")
    def test_callback_marks_paid_after_paystack_confirms(self, verify):
        order = self.make_order()
        verify.return_value = self.verified(order)
        self.client.login(username="buyer", password=PASSWORD)
        response = self.client.get(reverse("payment_callback"), {"reference": order.reference})
        self.assertEqual(response.status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PAID)

    def test_callback_hides_orders_from_other_users(self):
        order = self.make_order()
        self.client.login(username="seller", password=PASSWORD)
        response = self.client.get(reverse("payment_callback"), {"reference": order.reference})
        self.assertEqual(response.status_code, 404)

    def test_buy_button_shown_when_seller_is_ready(self):
        listing = self.product()
        self.client.login(username="buyer", password=PASSWORD)
        response = self.client.get(reverse("listing_detail", args=[listing.id]))
        self.assertContains(response, "Buy now and pay with Paystack")

    def test_buy_button_hidden_when_seller_has_no_payout(self):
        self.payout.is_active = False
        self.payout.save()
        listing = self.product()
        self.client.login(username="buyer", password=PASSWORD)
        response = self.client.get(reverse("listing_detail", args=[listing.id]))
        self.assertNotContains(response, "Buy now and pay with Paystack")


    def test_commission_is_percentage_when_above_minimum(self):
        from .payments import commission_for

        with self.settings(
            PAYSTACK_COMMISSION_PERCENT=Decimal("5"),
            PAYSTACK_MINIMUM_COMMISSION=Decimal("200"),
        ):
            self.assertEqual(commission_for(Decimal("20000.00")), Decimal("1000.00"))

    def test_commission_never_exceeds_the_price(self):
        from .payments import commission_for

        with self.settings(
            PAYSTACK_COMMISSION_PERCENT=Decimal("5"),
            PAYSTACK_MINIMUM_COMMISSION=Decimal("200"),
        ):
            self.assertEqual(commission_for(Decimal("50.00")), Decimal("50.00"))

@override_settings(PAYSTACK_SECRET_KEY=SECRET, PAYSTACK_MAX_ONLINE_PRICE=Decimal("500000"))
class OnlineRulesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.seller = User.objects.create_user("seller", password=PASSWORD)
        cls.buyer = User.objects.create_user("buyer", password=PASSWORD, email="buyer@example.com")
        cls.category = Category.objects.create(name="Phones", slug="phones")
        cls.rentals = Category.objects.create(
            name="Houses & Rentals", slug="houses-rentals", online_payment_allowed=False
        )
        SellerPayout.objects.create(
            user=cls.seller,
            business_name="Seller Shop",
            subaccount_code="ACCT_rules123",
            bank_name="Test Bank",
            account_last4="1234",
        )

    def product(self, **kwargs):
        data = dict(
            owner=self.seller,
            title="Used phone",
            listing_type=Listing.ListingType.PRODUCT,
            category=self.category,
            description="Works well",
            location="Zaria",
            state="kaduna",
            contact_phone="2348012345678",
            price=Decimal("5000.00"),
            condition="used",
            status=Listing.Status.ACTIVE,
        )
        data.update(kwargs)
        return Listing.objects.create(**data)

    def test_ready_listing_can_be_bought_online(self):
        self.assertTrue(self.product().can_buy_online)

    def test_rental_category_cannot_be_bought_online(self):
        self.assertFalse(self.product(category=self.rentals).can_buy_online)

    def test_price_above_limit_cannot_be_bought_online(self):
        self.assertFalse(self.product(price=Decimal("500000.01")).can_buy_online)

    def test_price_at_limit_can_be_bought_online(self):
        self.assertTrue(self.product(price=Decimal("500000")).can_buy_online)

    def test_pending_listing_cannot_be_bought_online(self):
        self.assertFalse(self.product(status=Listing.Status.PENDING).can_buy_online)

    def test_buy_is_refused_for_rental(self):
        listing = self.product(category=self.rentals)
        self.client.login(username="buyer", password=PASSWORD)
        self.client.post(reverse("buy_listing", args=[listing.id]))
        self.assertEqual(Order.objects.count(), 0)

    def test_buy_button_hidden_for_rental(self):
        listing = self.product(category=self.rentals)
        self.client.login(username="buyer", password=PASSWORD)
        response = self.client.get(reverse("listing_detail", args=[listing.id]))
        self.assertNotContains(response, "Buy now and pay with Paystack")

    def test_card_shows_formatted_price_and_condition(self):
        self.product(price=Decimal("5000"), title="Formatted phone")
        response = self.client.get(reverse("home"))
        self.assertContains(response, "5,000")
        self.assertContains(response, "Used")