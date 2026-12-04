import json
import os
import shutil
import tempfile
from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from .models import (
    Category,
    ContactMessage,
    Favorite,
    Listing,
    ListingImage,
    Rating,
    Report,
)

PASSWORD = "Pass12345!x"

# Photos created by tests go into a temporary folder, never into your real media folder.
TEMP_MEDIA = tempfile.mkdtemp()


def make_image_file(name="new.png"):
    buffer = BytesIO()
    Image.new("RGB", (10, 10), "red").save(buffer, "PNG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")


class BaseTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.owner = User.objects.create_user("owner", password=PASSWORD)
        cls.other = User.objects.create_user("other", password=PASSWORD)
        cls.category = Category.objects.create(name="Tailors", slug="tailors")

    def make_listing(self, **kwargs):
        data = dict(
            owner=self.owner,
            title="Test listing",
            listing_type=Listing.ListingType.SERVICE,
            category=self.category,
            description="Test description",
            location="Zaria",
            contact_phone="2348012345678",
        )
        data.update(kwargs)
        return Listing.objects.create(**data)


class ListingWorkflowTests(BaseTestCase):
    def test_new_listing_is_pending(self):
        self.assertEqual(self.make_listing().status, Listing.Status.PENDING)

    def test_pending_listing_hidden_from_home(self):
        self.make_listing(title="Hidden one")
        response = self.client.get(reverse("home"))
        self.assertNotContains(response, "Hidden one")

    def test_active_listing_shown_on_home(self):
        self.make_listing(title="Visible one", status=Listing.Status.ACTIVE)
        response = self.client.get(reverse("home"))
        self.assertContains(response, "Visible one")

    def test_home_page_hides_phone_numbers_from_visitors(self):
        self.make_listing(
            title="Card test",
            status=Listing.Status.ACTIVE,
            contact_phone="2348077777777",
            contact_whatsapp="2348077777777",
        )
        response = self.client.get(reverse("home"))
        self.assertContains(response, "Card test")
        self.assertNotContains(response, "2348077777777")
        self.assertNotContains(response, "wa.me")

    def test_search_by_category_name(self):
        self.make_listing(title="Suit sewing", status=Listing.Status.ACTIVE)
        response = self.client.get(reverse("home"), {"q": "tailor"})
        self.assertContains(response, "Suit sewing")

    def test_add_listing_requires_login(self):
        response = self.client.get(reverse("add_listing"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response.url)

    def test_owner_can_open_edit_page(self):
        listing = self.make_listing()
        self.client.login(username="owner", password=PASSWORD)
        response = self.client.get(reverse("edit_listing", args=[listing.id]))
        self.assertEqual(response.status_code, 200)

    def test_other_user_cannot_edit(self):
        listing = self.make_listing()
        self.client.login(username="other", password=PASSWORD)
        response = self.client.get(reverse("edit_listing", args=[listing.id]))
        self.assertEqual(response.status_code, 404)

    def test_other_user_cannot_delete(self):
        listing = self.make_listing()
        self.client.login(username="other", password=PASSWORD)
        response = self.client.post(reverse("delete_listing", args=[listing.id]))
        self.assertEqual(response.status_code, 404)
        self.assertTrue(Listing.objects.filter(id=listing.id).exists())


class DetailPageTests(BaseTestCase):
    def test_active_listing_detail_is_public(self):
        listing = self.make_listing(title="Public ad", status=Listing.Status.ACTIVE)
        response = self.client.get(reverse("listing_detail", args=[listing.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Public ad")

    def test_pending_listing_detail_hidden_from_visitors(self):
        listing = self.make_listing()
        response = self.client.get(reverse("listing_detail", args=[listing.id]))
        self.assertEqual(response.status_code, 404)

    def test_owner_can_see_own_pending_listing(self):
        listing = self.make_listing()
        self.client.login(username="owner", password=PASSWORD)
        response = self.client.get(reverse("listing_detail", args=[listing.id]))
        self.assertEqual(response.status_code, 200)

    def test_visitor_sees_buttons_that_lead_to_login(self):
        listing = self.make_listing(
            title="Contact test",
            status=Listing.Status.ACTIVE,
            contact_phone="2348099999999",
            contact_whatsapp="2348099999999",
        )
        response = self.client.get(reverse("listing_detail", args=[listing.id]))
        # The buttons are visible, but the number is not in the page.
        self.assertContains(response, ">Call</a>")
        self.assertContains(response, ">WhatsApp</a>")
        self.assertNotContains(response, "2348099999999")
        self.assertNotContains(response, "tel:")
        self.assertNotContains(response, "wa.me")

    def test_logged_in_user_can_see_phone_number(self):
        listing = self.make_listing(
            title="Contact test",
            status=Listing.Status.ACTIVE,
            contact_phone="2348099999999",
        )
        self.client.login(username="other", password=PASSWORD)
        response = self.client.get(reverse("listing_detail", args=[listing.id]))
        self.assertContains(response, "2348099999999")


class ReportTests(BaseTestCase):
    def setUp(self):
        self.listing = self.make_listing(status=Listing.Status.ACTIVE)
        self.url = reverse("report_listing", args=[self.listing.id])

    def test_report_requires_login(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response.url)

    def test_user_can_report_a_listing(self):
        self.client.login(username="other", password=PASSWORD)
        response = self.client.post(self.url, {"reason": "scam", "details": "Asked for money first"})
        self.assertRedirects(response, reverse("report_thanks"))
        self.assertEqual(Report.objects.count(), 1)

    def test_owner_cannot_report_own_listing(self):
        self.client.login(username="owner", password=PASSWORD)
        self.client.post(self.url, {"reason": "scam"})
        self.assertEqual(Report.objects.count(), 0)

    def test_same_user_cannot_report_twice(self):
        self.client.login(username="other", password=PASSWORD)
        self.client.post(self.url, {"reason": "scam"})
        self.client.post(self.url, {"reason": "fake"})
        self.assertEqual(Report.objects.count(), 1)

    def test_three_reports_hide_the_listing(self):
        User = get_user_model()
        for name in ("a", "b", "c"):
            User.objects.create_user(name, password=PASSWORD)
            self.client.login(username=name, password=PASSWORD)
            self.client.post(self.url, {"reason": "scam"})
            self.client.logout()
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.status, Listing.Status.PENDING)


class LifecycleTests(BaseTestCase):
    def valid_data(self):
        return {
            "title": "Edited title",
            "listing_type": "service",
            "category": self.category.id,
            "description": "New text",
            "price": "",
            "state": "kaduna",
            "location": "Zaria",
            "contact_phone": "2348012345678",
            "contact_whatsapp": "",
        }

    def test_editing_active_listing_sends_it_back_to_pending(self):
        listing = self.make_listing(status=Listing.Status.ACTIVE)
        self.client.login(username="owner", password=PASSWORD)
        self.client.post(reverse("edit_listing", args=[listing.id]), self.valid_data())
        listing.refresh_from_db()
        self.assertEqual(listing.status, Listing.Status.PENDING)
        self.assertEqual(listing.title, "Edited title")

    def test_owner_can_mark_listing_as_sold(self):
        listing = self.make_listing(title="Sold item", status=Listing.Status.ACTIVE)
        self.client.login(username="owner", password=PASSWORD)
        self.client.post(reverse("close_listing", args=[listing.id]))
        listing.refresh_from_db()
        self.assertEqual(listing.status, Listing.Status.CLOSED)
        self.assertNotContains(self.client.get(reverse("home")), "Sold item")

    def test_other_user_cannot_mark_listing_as_sold(self):
        listing = self.make_listing(status=Listing.Status.ACTIVE)
        self.client.login(username="other", password=PASSWORD)
        response = self.client.post(reverse("close_listing", args=[listing.id]))
        self.assertEqual(response.status_code, 404)
        listing.refresh_from_db()
        self.assertEqual(listing.status, Listing.Status.ACTIVE)

    def test_mark_sold_requires_post(self):
        listing = self.make_listing(status=Listing.Status.ACTIVE)
        self.client.login(username="owner", password=PASSWORD)
        response = self.client.get(reverse("close_listing", args=[listing.id]))
        self.assertEqual(response.status_code, 405)


class InfoPageTests(TestCase):
    def test_info_pages_load(self):
        for name in ("rules", "privacy", "help"):
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_help_page_does_not_say_payments_are_not_handled(self):
        response = self.client.get(reverse("help"))
        self.assertNotContains(response, "do not handle payments")
        self.assertContains(response, "Buy now and pay with Paystack")

    def test_rules_page_does_not_tell_buyers_to_pay_only_after_inspection(self):
        response = self.client.get(reverse("rules"))
        self.assertNotContains(response, "Never pay before you see")
        self.assertContains(response, "Online payments")



class ContactTests(BaseTestCase):
    def message_data(self):
        return {
            "name": "Other",
            "reply_contact": "2348012345678",
            "topic": "appeal",
            "message": "Please review my listing.",
        }

    def test_contact_requires_login(self):
        response = self.client.get(reverse("contact"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response.url)

    def test_user_can_send_message(self):
        self.client.login(username="other", password=PASSWORD)
        response = self.client.post(reverse("contact"), self.message_data())
        self.assertRedirects(response, reverse("help"))
        self.assertEqual(ContactMessage.objects.count(), 1)
        self.assertEqual(ContactMessage.objects.first().user, self.other)

    def test_daily_message_limit(self):
        self.client.login(username="other", password=PASSWORD)
        for _ in range(6):
            self.client.post(reverse("contact"), self.message_data())
        self.assertEqual(ContactMessage.objects.count(), 5)


class ListingLimitTests(BaseTestCase):
    def valid_data(self):
        return {
            "title": "New listing",
            "listing_type": "service",
            "category": self.category.id,
            "description": "Some text",
            "price": "",
            "state": "kaduna",
            "location": "Zaria",
            "contact_phone": "2348012345678",
            "contact_whatsapp": "",
        }

    def test_user_under_limit_can_publish(self):
        self.client.login(username="owner", password=PASSWORD)
        self.client.post(reverse("add_listing"), self.valid_data())
        self.assertEqual(Listing.objects.filter(owner=self.owner).count(), 1)

    def test_daily_listing_limit(self):
        for i in range(5):
            self.make_listing(title=f"Earlier listing {i}")
        self.client.login(username="owner", password=PASSWORD)
        response = self.client.post(reverse("add_listing"), self.valid_data())
        self.assertRedirects(response, reverse("my_listings"))
        self.assertEqual(Listing.objects.filter(owner=self.owner).count(), 5)


class SearchFilterTests(BaseTestCase):
    def setUp(self):
        self.phones = Category.objects.create(name="Phones", slug="phones")

    def active(self, **kwargs):
        kwargs.setdefault("status", Listing.Status.ACTIVE)
        return self.make_listing(**kwargs)

    def test_filter_by_category(self):
        self.active(title="Suit sewing")
        self.active(title="Cheap phone", category=self.phones)
        response = self.client.get(reverse("home"), {"category": "phones"})
        self.assertContains(response, "Cheap phone")
        self.assertNotContains(response, "Suit sewing")

    def test_filter_by_location(self):
        self.active(title="Samaru tailor", location="Samaru, Zaria")
        self.active(title="Sabon Gari tailor", location="Sabon Gari")
        response = self.client.get(reverse("home"), {"location": "samaru"})
        self.assertContains(response, "Samaru tailor")
        self.assertNotContains(response, "Sabon Gari tailor")

    def test_filter_by_price_range(self):
        self.active(title="Low price item", price="1000")
        self.active(title="Mid price item", price="5000")
        self.active(title="High price item", price="90000")
        response = self.client.get(
            reverse("home"), {"min_price": "2000", "max_price": "10000"}
        )
        self.assertContains(response, "Mid price item")
        self.assertNotContains(response, "Low price item")
        self.assertNotContains(response, "High price item")

    def test_invalid_price_is_ignored(self):
        self.active(title="Still visible")
        response = self.client.get(reverse("home"), {"min_price": "abc"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Still visible")

    def test_sort_by_price_low_to_high(self):
        self.active(title="Pricey thing", price="9000")
        self.active(title="Cheap thing", price="500")
        response = self.client.get(reverse("home"), {"sort": "price_low"})
        html = response.content.decode()
        self.assertLess(html.index("Cheap thing"), html.index("Pricey thing"))

    def test_pagination_shows_twelve_per_page(self):
        # Relies on newest-first ordering: the last-created items appear on page 1.
        for i in range(13):
            self.active(title=f"Item {i:02d}")
        first = self.client.get(reverse("home"))
        self.assertContains(first, "Item 12")
        self.assertNotContains(first, "Item 00")
        second = self.client.get(reverse("home"), {"page": 2})
        self.assertContains(second, "Item 00")


class SellerProfileTests(BaseTestCase):
    def test_seller_page_lists_only_active_listings(self):
        self.make_listing(title="Active ad", status=Listing.Status.ACTIVE)
        self.make_listing(title="Pending ad")
        self.make_listing(title="Sold ad", status=Listing.Status.CLOSED)
        response = self.client.get(reverse("seller_profile", args=["owner"]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Active ad")
        self.assertNotContains(response, "Pending ad")
        self.assertNotContains(response, "Sold ad")

    def test_unknown_seller_gives_404(self):
        response = self.client.get(reverse("seller_profile", args=["nobody"]))
        self.assertEqual(response.status_code, 404)

    def test_seller_page_does_not_show_email(self):
        self.owner.email = "private-owner@example.com"
        self.owner.save()
        self.make_listing(status=Listing.Status.ACTIVE)
        response = self.client.get(reverse("seller_profile", args=["owner"]))
        self.assertNotContains(response, "private-owner@example.com")

    def test_listing_detail_links_to_seller_page(self):
        listing = self.make_listing(status=Listing.Status.ACTIVE)
        response = self.client.get(reverse("listing_detail", args=[listing.id]))
        self.assertContains(response, reverse("seller_profile", args=["owner"]))


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class PhotoManagementTests(BaseTestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEMP_MEDIA, ignore_errors=True)

    def valid_data(self):
        return {
            "title": "With photos",
            "listing_type": "service",
            "category": self.category.id,
            "description": "Some text",
            "price": "",
            "state": "kaduna",
            "location": "Zaria",
            "contact_phone": "2348012345678",
            "contact_whatsapp": "",
        }

    def add_photo(self, listing, name="old.png"):
        return ListingImage.objects.create(listing=listing, image=make_image_file(name))

    def test_owner_can_remove_own_photo(self):
        listing = self.make_listing()
        image = self.add_photo(listing)
        self.client.login(username="owner", password=PASSWORD)
        response = self.client.post(reverse("delete_photo", args=[listing.id, image.id]))
        self.assertRedirects(response, reverse("edit_listing", args=[listing.id]))
        self.assertFalse(ListingImage.objects.filter(id=image.id).exists())

    def test_other_user_cannot_remove_photo(self):
        listing = self.make_listing()
        image = self.add_photo(listing)
        self.client.login(username="other", password=PASSWORD)
        response = self.client.post(reverse("delete_photo", args=[listing.id, image.id]))
        self.assertEqual(response.status_code, 404)
        self.assertTrue(ListingImage.objects.filter(id=image.id).exists())

    def test_remove_photo_requires_post(self):
        listing = self.make_listing()
        image = self.add_photo(listing)
        self.client.login(username="owner", password=PASSWORD)
        response = self.client.get(reverse("delete_photo", args=[listing.id, image.id]))
        self.assertEqual(response.status_code, 405)

    def test_removed_photo_file_is_deleted_from_disk(self):
        listing = self.make_listing()
        image = self.add_photo(listing)
        path = image.image.path
        self.assertTrue(os.path.exists(path))
        self.client.login(username="owner", password=PASSWORD)
        self.client.post(reverse("delete_photo", args=[listing.id, image.id]))
        self.assertFalse(os.path.exists(path))

    def test_photo_can_be_added_when_under_the_limit(self):
        listing = self.make_listing()
        self.add_photo(listing)
        self.client.login(username="owner", password=PASSWORD)
        data = self.valid_data()
        data["photo"] = make_image_file("second.png")
        self.client.post(reverse("edit_listing", args=[listing.id]), data)
        self.assertEqual(listing.images.count(), 2)

    def test_photo_limit_is_enforced(self):
        listing = self.make_listing()
        for i in range(5):
            self.add_photo(listing, f"p{i}.png")
        self.client.login(username="owner", password=PASSWORD)
        data = self.valid_data()
        data["photo"] = make_image_file("sixth.png")
        response = self.client.post(reverse("edit_listing", args=[listing.id]), data)
        # The form is shown again with an error, and nothing is saved.
        self.assertEqual(response.status_code, 200)
        self.assertFormError(
            response.context["form"],
            "photo",
            "This listing already has 5 photos. Remove one before adding another.",
        )
        self.assertEqual(listing.images.count(), 5)


class EditPageRenderingTests(BaseTestCase):
    def test_edit_page_renders_the_form(self):
        listing = self.make_listing()
        self.client.login(username="owner", password=PASSWORD)
        response = self.client.get(reverse("edit_listing", args=[listing.id]))
        self.assertContains(response, "Save changes")
        self.assertNotContains(response, "def edit_listing")


class NationwideTests(BaseTestCase):
    def valid_data(self, **extra):
        data = {
            "title": "Nationwide listing",
            "listing_type": "service",
            "category": self.category.id,
            "description": "Some text",
            "price": "",
            "location": "Ikeja",
            "contact_phone": "2348012345678",
            "contact_whatsapp": "",
        }
        data.update(extra)
        return data

    def test_filter_by_state(self):
        self.make_listing(title="Lagos tailor", state="lagos", status=Listing.Status.ACTIVE)
        self.make_listing(title="Kano tailor", state="kano", status=Listing.Status.ACTIVE)
        response = self.client.get(reverse("home"), {"state": "lagos"})
        self.assertContains(response, "Lagos tailor")
        self.assertNotContains(response, "Kano tailor")

    def test_unknown_state_filter_is_ignored(self):
        self.make_listing(title="Still shown", state="kano", status=Listing.Status.ACTIVE)
        response = self.client.get(reverse("home"), {"state": "narnia"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Still shown")

    def test_listing_shows_state_name(self):
        self.make_listing(title="Akwa ad", state="akwa-ibom", status=Listing.Status.ACTIVE)
        response = self.client.get(reverse("seller_profile", args=["owner"]))
        self.assertContains(response, "Akwa Ibom")

    def test_state_is_required_when_publishing(self):
        self.client.login(username="owner", password=PASSWORD)
        self.client.post(reverse("add_listing"), self.valid_data())
        self.assertEqual(Listing.objects.filter(owner=self.owner).count(), 0)

    def test_publish_with_state(self):
        self.client.login(username="owner", password=PASSWORD)
        self.client.post(reverse("add_listing"), self.valid_data(state="lagos"))
        listing = Listing.objects.get(owner=self.owner)
        self.assertEqual(listing.state, "lagos")


class InstallableAppTests(TestCase):
    def test_manifest_is_valid_json_with_icons(self):
        response = self.client.get(reverse("manifest"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("manifest+json", response["Content-Type"])
        data = json.loads(response.content)
        self.assertEqual(data["name"], "KWAREWA")
        self.assertEqual(data["start_url"], "/")
        self.assertEqual(data["display"], "standalone")
        sizes = {icon["sizes"] for icon in data["icons"]}
        self.assertIn("192x192", sizes)
        self.assertIn("512x512", sizes)

    def test_service_worker_is_served_from_the_site_root(self):
        response = self.client.get("/sw.js")
        self.assertEqual(response.status_code, 200)
        self.assertIn("javascript", response["Content-Type"])
        self.assertContains(response, "addEventListener")

    def test_offline_page_has_no_account_details(self):
        user = get_user_model().objects.create_user("secretname", password=PASSWORD)
        self.client.force_login(user)
        response = self.client.get(reverse("offline"))
        self.assertContains(response, "You are offline")
        self.assertNotContains(response, "secretname")

    def test_pages_link_to_the_manifest(self):
        response = self.client.get(reverse("home"))
        self.assertContains(response, 'rel="manifest"')
        self.assertContains(response, "serviceWorker")


class RatingTests(BaseTestCase):
    def setUp(self):
        self.url = reverse("rate_seller", args=["owner"])

    def rate(self, stars=4, comment="Great work"):
        return self.client.post(self.url, {"stars": stars, "comment": comment})

    def test_rating_requires_login(self):
        response = self.client.post(self.url, {"stars": 5})
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response.url)
        self.assertEqual(Rating.objects.count(), 0)

    def test_user_can_rate_a_seller(self):
        self.client.login(username="other", password=PASSWORD)
        self.rate(5, "Excellent tailor")
        rating = Rating.objects.get()
        self.assertEqual(rating.rater, self.other)
        self.assertEqual(rating.rated_user, self.owner)
        self.assertEqual(rating.stars, 5)

    def test_rating_again_updates_instead_of_duplicating(self):
        self.client.login(username="other", password=PASSWORD)
        self.rate(2, "Late")
        self.rate(5, "Came back and fixed it")
        self.assertEqual(Rating.objects.count(), 1)
        self.assertEqual(Rating.objects.get().stars, 5)

    def test_user_cannot_rate_themselves(self):
        self.client.login(username="owner", password=PASSWORD)
        self.rate(5)
        self.assertEqual(Rating.objects.count(), 0)

    def test_stars_must_be_between_one_and_five(self):
        self.client.login(username="other", password=PASSWORD)
        response = self.rate(6)
        self.assertIn("stars", response.context["form"].errors)
        self.rate(0)
        self.assertEqual(Rating.objects.count(), 0)

    def test_unknown_seller_gives_404(self):
        self.client.login(username="other", password=PASSWORD)
        response = self.client.get(reverse("rate_seller", args=["nobody"]))
        self.assertEqual(response.status_code, 404)

    def test_daily_rating_limit(self):
        User = get_user_model()
        for i in range(10):
            seller = User.objects.create_user(f"seller{i}", password=PASSWORD)
            Rating.objects.create(rater=self.other, rated_user=seller, stars=4)
        self.client.login(username="other", password=PASSWORD)
        self.rate(5)
        self.assertFalse(Rating.objects.filter(rated_user=self.owner).exists())

    def test_database_blocks_self_rating(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Rating.objects.create(rater=self.owner, rated_user=self.owner, stars=5)

    def test_seller_page_shows_average_and_reviews(self):
        Rating.objects.create(rater=self.other, rated_user=self.owner, stars=4, comment="Neat stitching")
        response = self.client.get(reverse("seller_profile", args=["owner"]))
        self.assertContains(response, "4.0")
        self.assertContains(response, "Neat stitching")

    def test_listing_page_shows_seller_rating(self):
        listing = self.make_listing(status=Listing.Status.ACTIVE)
        Rating.objects.create(rater=self.other, rated_user=self.owner, stars=5)
        response = self.client.get(reverse("listing_detail", args=[listing.id]))
        self.assertContains(response, "5.0")
        self.assertContains(response, "1 rating")

    def test_user_can_remove_own_rating(self):
        Rating.objects.create(rater=self.other, rated_user=self.owner, stars=3)
        self.client.login(username="other", password=PASSWORD)
        self.client.post(reverse("delete_rating", args=["owner"]))
        self.assertEqual(Rating.objects.count(), 0)

    def test_user_cannot_remove_someone_elses_rating(self):
        get_user_model().objects.create_user("third", password=PASSWORD)
        Rating.objects.create(rater=self.other, rated_user=self.owner, stars=3)
        self.client.login(username="third", password=PASSWORD)
        response = self.client.post(reverse("delete_rating", args=["owner"]))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(Rating.objects.count(), 1)


class FavoriteTests(BaseTestCase):
    def setUp(self):
        self.listing = self.make_listing(title="Saveable ad", status=Listing.Status.ACTIVE)
        self.url = reverse("toggle_favorite", args=[self.listing.id])

    def test_saving_requires_login(self):
        response = self.client.post(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response.url)
        self.assertEqual(Favorite.objects.count(), 0)

    def test_user_can_save_and_unsave(self):
        self.client.login(username="other", password=PASSWORD)
        self.client.post(self.url)
        self.assertEqual(Favorite.objects.filter(user=self.other).count(), 1)
        self.client.post(self.url)
        self.assertEqual(Favorite.objects.filter(user=self.other).count(), 0)

    def test_owner_cannot_save_own_listing(self):
        self.client.login(username="owner", password=PASSWORD)
        self.client.post(self.url)
        self.assertEqual(Favorite.objects.count(), 0)

    def test_pending_listing_cannot_be_saved(self):
        pending = self.make_listing(title="Pending ad")
        self.client.login(username="other", password=PASSWORD)
        response = self.client.post(reverse("toggle_favorite", args=[pending.id]))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(Favorite.objects.count(), 0)

    def test_saving_requires_post(self):
        self.client.login(username="other", password=PASSWORD)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 405)

    def test_saved_page_requires_login(self):
        response = self.client.get(reverse("favorites"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response.url)

    def test_saved_page_shows_only_my_saved_active_listings(self):
        third = get_user_model().objects.create_user("third", password=PASSWORD)
        not_saved = self.make_listing(title="Not saved ad", status=Listing.Status.ACTIVE)
        thirds_pick = self.make_listing(title="Third persons ad", status=Listing.Status.ACTIVE)
        sold = self.make_listing(title="Sold saved ad", status=Listing.Status.ACTIVE)
        Favorite.objects.create(user=self.other, listing=self.listing)
        Favorite.objects.create(user=self.other, listing=sold)
        Favorite.objects.create(user=third, listing=thirds_pick)
        sold.status = Listing.Status.CLOSED
        sold.save()
        self.client.login(username="other", password=PASSWORD)
        response = self.client.get(reverse("favorites"))
        self.assertContains(response, "Saveable ad")
        self.assertNotContains(response, "Not saved ad")
        self.assertNotContains(response, "Third persons ad")
        self.assertNotContains(response, "Sold saved ad")

    def test_detail_page_shows_save_button_to_other_users_only(self):
        detail = reverse("listing_detail", args=[self.listing.id])
        self.client.login(username="other", password=PASSWORD)
        self.assertContains(self.client.get(detail), "Save listing")
        self.client.logout()
        self.client.login(username="owner", password=PASSWORD)
        self.assertNotContains(self.client.get(detail), "Save listing")

from urllib.parse import urlparse

from django.core import mail


class PasswordResetTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            "resetter", email="reset@example.com", password=PASSWORD
        )

    def test_reset_email_sent_for_known_address(self):
        self.client.post(reverse("password_reset"), {"email": "reset@example.com"})
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("/accounts/reset/", mail.outbox[0].body)

    def test_unknown_address_gets_same_response_and_no_email(self):
        response = self.client.post(reverse("password_reset"), {"email": "nobody@example.com"})
        self.assertRedirects(response, reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 0)

    def test_full_reset_changes_the_password(self):
        self.client.post(reverse("password_reset"), {"email": "reset@example.com"})
        link = next(w for w in mail.outbox[0].body.split() if "/accounts/reset/" in w)
        path = urlparse(link).path
        response = self.client.get(path, follow=True)
        set_url = response.redirect_chain[-1][0]
        self.client.post(
            set_url,
            {"new_password1": "Brand-new-7x!pass", "new_password2": "Brand-new-7x!pass"},
        )
        self.assertTrue(
            self.client.login(username="resetter", password="Brand-new-7x!pass")
        )

    def test_registration_requires_an_email(self):
        response = self.client.post(
            reverse("register"),
            {"username": "noemail", "password1": "Strong-pass-2026!", "password2": "Strong-pass-2026!"},
        )
        self.assertFalse(get_user_model().objects.filter(username="noemail").exists())

    def test_registration_rejects_duplicate_email(self):
        self.client.post(
            reverse("register"),
            {
                "username": "second",
                "email": "RESET@example.com",
                "password1": "Strong-pass-2026!",
                "password2": "Strong-pass-2026!",
            },
        )
        self.assertFalse(get_user_model().objects.filter(username="second").exists())

class ConditionTests(BaseTestCase):
    def data(self, **extra):
        data = {
            "title": "Used phone",
            "listing_type": "product",
            "category": self.category.id,
            "description": "Some text",
            "price": "50000",
            "state": "kaduna",
            "location": "Zaria",
            "contact_phone": "2348012345678",
            "contact_whatsapp": "",
        }
        data.update(extra)
        return data

    def test_product_needs_a_condition(self):
        self.client.login(username="owner", password=PASSWORD)
        self.client.post(reverse("add_listing"), self.data())
        self.assertEqual(Listing.objects.filter(owner=self.owner).count(), 0)

    def test_product_is_saved_with_its_condition(self):
        self.client.login(username="owner", password=PASSWORD)
        self.client.post(reverse("add_listing"), self.data(condition="used"))
        self.assertEqual(Listing.objects.get(owner=self.owner).condition, "used")

    def test_service_condition_is_cleared(self):
        self.client.login(username="owner", password=PASSWORD)
        self.client.post(
            reverse("add_listing"), self.data(listing_type="service", condition="used")
        )
        self.assertEqual(Listing.objects.get(owner=self.owner).condition, "")