from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from unittest.mock import patch

from .models import (
    CURRENT_TERMS_VERSION,
    Category,
    Listing,
    Order,
    OrderEvent,
    SellerDebt,
    SellerPayout,
    SellerProfile,
)
from .payments import PaystackError, check_refund_status, refund_order

PASSWORD = "Pass12345!x"
REQUEST = "marketplace.payments._request"


@override_settings(
    PAYSTACK_SECRET_KEY="sk_test_refund_tests",
    PAYSTACK_COMMISSION_PERCENT=Decimal("5"),
    PAYSTACK_MINIMUM_COMMISSION=Decimal("200"),
    PAYSTACK_FEE_BEARER="subaccount",
)
class RefundTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.seller = User.objects.create_user("seller", password=PASSWORD, email="s@example.com")
        self.buyer = User.objects.create_user("buyer", password=PASSWORD, email="b@example.com")
        self.staff = User.objects.create_superuser("boss", "boss@example.com", PASSWORD)
        self.category = Category.objects.create(name="Phones", slug="phones-refund")
        SellerPayout.objects.create(
            user=self.seller,
            business_name="Shop",
            subaccount_code="ACCT_refund",
            bank_name="Bank",
            account_last4="1234",
        )
        SellerProfile.objects.create(user=self.seller, verified_at=timezone.now())
        self.listing = Listing.objects.create(
            owner=self.seller,
            title="Phone",
            listing_type=Listing.ListingType.PRODUCT,
            category=self.category,
            description="Works well",
            location="Zaria",
            state="kaduna",
            contact_phone="2348012345678",
            price=Decimal("8000"),
            condition="used",
            status=Listing.Status.ACTIVE,
        )
        self.count = 0

    def paid_order(self, **kwargs):
        self.count += 1
        data = dict(
            reference=f"KWR-refund-{self.count:04d}",
            buyer=self.buyer,
            seller=self.seller,
            listing=self.listing,
            listing_title="Phone",
            amount=Decimal("8000.00"),
            commission=Decimal("400.00"),
            subaccount_code="ACCT_refund",
            status=Order.Status.PAID,
            paystack_transaction_id=1000 + self.count,
            paid_at=timezone.now(),
        )
        data.update(kwargs)
        return Order.objects.create(**data)

    @patch(REQUEST, return_value={"status": "pending"})
    def test_refund_records_debt_as_sale_minus_commission(self, request):
        order = self.paid_order()
        refund_order(order, self.staff)
        order.refresh_from_db()
        self.assertEqual(order.refund_reference, f"RF-{order.reference}")
        self.assertEqual(order.refund_status, "pending")
        debt = SellerDebt.objects.get(order=order)
        self.assertEqual(debt.amount, Decimal("7600.00"))
        self.assertEqual(debt.status, SellerDebt.Status.OWED)
        method, path, payload = request.call_args[0]
        self.assertEqual((method, path), ("POST", "/refund"))
        self.assertEqual(payload["amount"], 800000)
        self.assertEqual(payload["transaction"], order.paystack_transaction_id)

    @patch(REQUEST, return_value={"status": "pending"})
    def test_order_cannot_be_refunded_twice(self, request):
        order = self.paid_order()
        refund_order(order, self.staff)
        with self.assertRaises(ValueError):
            refund_order(Order.objects.get(pk=order.pk), self.staff)
        self.assertEqual(SellerDebt.objects.count(), 1)
        self.assertEqual(request.call_count, 1)

    @patch(REQUEST, side_effect=PaystackError("Paystack refused the request (HTTP 409)."))
    def test_paystack_refusal_records_nothing(self, request):
        order = self.paid_order()
        with self.assertRaises(PaystackError):
            refund_order(order, self.staff)
        order.refresh_from_db()
        self.assertEqual(order.refund_reference, "")
        self.assertFalse(SellerDebt.objects.exists())

    @patch(REQUEST)
    def test_unpaid_order_cannot_be_refunded(self, request):
        order = self.paid_order(status=Order.Status.PENDING)
        with self.assertRaises(ValueError):
            refund_order(order, self.staff)
        request.assert_not_called()

    @patch(REQUEST, return_value={"status": "pending"})
    def test_seller_with_debt_cannot_sell_online(self, request):
        refund_order(self.paid_order(), self.staff)
        self.assertFalse(Listing.objects.get(pk=self.listing.pk).can_buy_online)

    @patch(REQUEST, return_value={"status": "pending"})
    def test_repaying_the_debt_restores_online_sales(self, request):
        order = self.paid_order()
        refund_order(order, self.staff)
        debt = SellerDebt.objects.get(order=order)
        debt.status = SellerDebt.Status.REPAID
        debt.repayment_reference = "TRF-0001"
        debt.save()
        self.assertTrue(Listing.objects.get(pk=self.listing.pk).can_buy_online)

    @patch(REQUEST, return_value={"status": "processed"})
    def test_status_check_marks_refund_processed(self, request):
        order = self.paid_order(refund_reference="RF-test", refund_status="pending")
        status = check_refund_status(order)
        order.refresh_from_db()
        self.assertEqual(status, "processed")
        self.assertIsNotNone(order.refunded_at)
        self.assertEqual(order.fulfilment_label, "Refunded")
        self.assertEqual(request.call_args[0][1], "/refund/RF-test")

    def test_outdated_terms_pause_online_sales(self):
        SellerPayout.objects.filter(user=self.seller).update(terms_version="2026-12-07")
        self.assertFalse(Listing.objects.get(pk=self.listing.pk).can_buy_online)

    def test_accepting_updated_terms_restores_online_sales(self):
        SellerPayout.objects.filter(user=self.seller).update(terms_version="2026-12-07")
        self.client.login(username="seller", password=PASSWORD)
        self.client.post(reverse("payout_accept_terms"), {"accept_terms": "yes"})
        payout = SellerPayout.objects.get(user=self.seller)
        self.assertEqual(payout.terms_version, CURRENT_TERMS_VERSION)
        self.assertTrue(Listing.objects.get(pk=self.listing.pk).can_buy_online)

    def test_accepting_terms_requires_the_tick(self):
        SellerPayout.objects.filter(user=self.seller).update(terms_version="2026-12-07")
        self.client.login(username="seller", password=PASSWORD)
        self.client.post(reverse("payout_accept_terms"), {})
        self.assertEqual(SellerPayout.objects.get(user=self.seller).terms_version, "2026-12-07")

    @patch(REQUEST, return_value={"status": "pending"})
    def test_admin_action_refunds_and_records_debt(self, request):
        order = self.paid_order()
        self.client.login(username="boss", password=PASSWORD)
        self.client.post(
            reverse("admin:marketplace_order_changelist"),
            {"action": "refund_and_record_debt", "_selected_action": [order.id]},
        )
        self.assertTrue(SellerDebt.objects.filter(order=order).exists())
        self.assertTrue(
            OrderEvent.objects.filter(order=order, action=OrderEvent.Action.REFUND_ISSUED).exists()
        )

    @patch(REQUEST, return_value={"status": "pending"})
    def test_seller_sees_amount_owed_and_the_pause(self, request):
        refund_order(self.paid_order(), self.staff)
        self.client.login(username="seller", password=PASSWORD)
        response = self.client.get(reverse("my_listings"))
        self.assertEqual(response.context["seller_owed"], Decimal("7600.00"))
        self.assertContains(response, "paused until your refund balance is repaid")