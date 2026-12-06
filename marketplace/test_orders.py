from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Order, OrderEvent
from .payments import apply_verified_payment, cancel_stale_orders

PASSWORD = "Pass12345!x"


class OrderFlowTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.seller = User.objects.create_user("seller", password=PASSWORD, email="seller@example.com")
        self.buyer = User.objects.create_user("buyer", password=PASSWORD, email="buyer@example.com")
        self.stranger = User.objects.create_user("stranger", password=PASSWORD, email="other@example.com")

    def make_order(self, status=Order.Status.PAID, **kwargs):
        data = dict(
            reference=f"KWR-test-{Order.objects.count() + 1}",
            buyer=self.buyer,
            seller=self.seller,
            listing=None,
            listing_title="Used phone",
            amount=Decimal("5000.00"),
            commission=Decimal("250.00"),
            subaccount_code="ACCT_test",
            status=status,
            paid_at=timezone.now() if status == Order.Status.PAID else None,
        )
        data.update(kwargs)
        return Order.objects.create(**data)

    def login(self, username):
        self.client.login(username=username, password=PASSWORD)

    def url(self, name, order):
        return reverse(name, args=[order.reference])

    # Seller actions

    def test_seller_marks_delivered_and_buyer_is_emailed(self):
        order = self.make_order()
        self.login("seller")
        self.client.post(self.url("order_mark_delivered", order))
        order.refresh_from_db()
        self.assertIsNotNone(order.delivered_at)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("buyer@example.com", mail.outbox[0].to)

    def test_buyer_cannot_mark_delivered(self):
        order = self.make_order()
        self.login("buyer")
        self.client.post(self.url("order_mark_delivered", order))
        order.refresh_from_db()
        self.assertIsNone(order.delivered_at)

    def test_cannot_mark_delivered_before_payment(self):
        order = self.make_order(status=Order.Status.PENDING)
        self.login("seller")
        self.client.post(self.url("order_mark_delivered", order))
        order.refresh_from_db()
        self.assertIsNone(order.delivered_at)

    # Buyer actions

    def test_buyer_confirms_receipt_after_delivery(self):
        order = self.make_order(delivered_at=timezone.now())
        self.login("buyer")
        self.client.post(self.url("order_confirm", order))
        order.refresh_from_db()
        self.assertIsNotNone(order.confirmed_at)

    def test_seller_cannot_confirm_receipt(self):
        order = self.make_order(delivered_at=timezone.now())
        self.login("seller")
        self.client.post(self.url("order_confirm", order))
        order.refresh_from_db()
        self.assertIsNone(order.confirmed_at)

    def test_buyer_reports_problem_within_window(self):
        order = self.make_order(delivered_at=timezone.now())
        self.login("buyer")
        self.client.post(
            self.url("order_report_problem", order),
            {"details": "Item was damaged when it arrived"},
        )
        order.refresh_from_db()
        self.assertIsNotNone(order.problem_reported_at)
        self.assertEqual(order.problem_details, "Item was damaged when it arrived")
        self.assertEqual(order.fulfilment_label, "Problem reported")

    def test_problem_refused_after_window(self):
        order = self.make_order(delivered_at=timezone.now() - timedelta(hours=25))
        self.login("buyer")
        self.client.post(self.url("order_report_problem", order), {"details": "Too late to report"})
        order.refresh_from_db()
        self.assertIsNone(order.problem_reported_at)
        self.assertEqual(order.fulfilment_label, "Completed")

    def test_problem_needs_a_real_description(self):
        order = self.make_order(delivered_at=timezone.now())
        self.login("buyer")
        self.client.post(self.url("order_report_problem", order), {"details": "bad"})
        order.refresh_from_db()
        self.assertIsNone(order.problem_reported_at)

    def test_confirmed_order_cannot_be_reported(self):
        order = self.make_order(delivered_at=timezone.now(), confirmed_at=timezone.now())
        self.login("buyer")
        self.client.post(self.url("order_report_problem", order), {"details": "Changed my mind"})
        order.refresh_from_db()
        self.assertIsNone(order.problem_reported_at)

    # Visibility

    def test_stranger_cannot_see_an_order(self):
        order = self.make_order()
        self.login("stranger")
        response = self.client.get(self.url("order_detail", order))
        self.assertEqual(response.status_code, 404)

    def test_sales_page_lists_only_paid_orders(self):
        self.make_order(listing_title="Paid one")
        self.make_order(status=Order.Status.PENDING, listing_title="Pending one")
        self.login("seller")
        response = self.client.get(reverse("sales"))
        self.assertContains(response, "Paid one")
        self.assertNotContains(response, "Pending one")

    def test_my_orders_shows_only_my_purchases(self):
        self.make_order(listing_title="Mine")
        self.login("buyer")
        self.assertContains(self.client.get(reverse("my_orders")), "Mine")
        self.login("stranger")
        self.assertNotContains(self.client.get(reverse("my_orders")), "Mine")

    # History and labels

    def test_each_step_is_recorded_in_order(self):
        order = self.make_order()
        self.login("seller")
        self.client.post(self.url("order_mark_delivered", order))
        self.login("buyer")
        self.client.post(self.url("order_confirm", order))
        actions = list(OrderEvent.objects.filter(order=order).values_list("action", flat=True))
        self.assertEqual(actions, ["delivered", "confirmed"])

    def test_fulfilment_label_moves_forward(self):
        order = self.make_order()
        self.assertEqual(order.fulfilment_label, "Awaiting delivery")
        order.delivered_at = timezone.now()
        self.assertEqual(order.fulfilment_label, "Delivered: buyer to confirm")
        order.delivered_at = timezone.now() - timedelta(hours=25)
        self.assertEqual(order.fulfilment_label, "Completed")

class StaleOrderTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.seller = User.objects.create_user("seller2", password=PASSWORD, email="s2@example.com")
        self.buyer = User.objects.create_user("buyer2", password=PASSWORD, email="b2@example.com")

    def make_order(self, status, age_minutes):
        order = Order.objects.create(
            reference=f"KWR-stale-{Order.objects.count() + 1}",
            buyer=self.buyer,
            seller=self.seller,
            listing=None,
            listing_title="Stale item",
            amount=Decimal("5000.00"),
            commission=Decimal("250.00"),
            subaccount_code="ACCT_test",
            status=status,
        )
        # created_at is set automatically on creation, so move it back in time directly.
        Order.objects.filter(pk=order.pk).update(
            created_at=timezone.now() - timedelta(minutes=age_minutes)
        )
        order.refresh_from_db()
        return order

    def test_old_unpaid_order_is_cancelled(self):
        order = self.make_order(Order.Status.PENDING, age_minutes=45)
        cancel_stale_orders()
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)

    def test_recent_unpaid_order_is_kept(self):
        order = self.make_order(Order.Status.PENDING, age_minutes=5)
        cancel_stale_orders()
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PENDING)

    def test_paid_order_is_never_cancelled(self):
        order = self.make_order(Order.Status.PAID, age_minutes=600)
        cancel_stale_orders()
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PAID)

    def test_my_orders_page_cancels_stale_orders(self):
        order = self.make_order(Order.Status.PENDING, age_minutes=45)
        self.client.login(username="buyer2", password=PASSWORD)
        self.client.get(reverse("my_orders"))
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)

    def test_late_payment_on_cancelled_order_is_still_honoured(self):
        order = self.make_order(Order.Status.CANCELLED, age_minutes=120)
        verified = {
            "status": "success",
            "id": 9001,
            "reference": order.reference,
            "amount": order.amount_kobo,
            "currency": "NGN",
        }
        outcome = apply_verified_payment(order.reference, verified)
        order.refresh_from_db()
        self.assertEqual(outcome, "paid")
        self.assertEqual(order.status, Order.Status.PAID)