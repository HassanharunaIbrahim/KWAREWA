from django.test import TestCase, override_settings
from django.urls import reverse

FORM = 'action="/ai/search/"'


@override_settings(AI_SEARCH_ENABLED=False, OPENAI_API_KEY="sk-test", OPENAI_MODEL="gpt-test")
class AISearchSwitchedOffTests(TestCase):
    def test_box_is_hidden_when_switched_off(self):
        response = self.client.get(reverse("home"))
        self.assertNotContains(response, FORM)

    def test_search_is_refused_when_switched_off(self):
        response = self.client.post(
            reverse("ai_search"), {"message": "phone in Zaria"}, follow=True
        )
        self.assertContains(response, "AI search is not available right now")


@override_settings(AI_SEARCH_ENABLED=True, OPENAI_API_KEY="", OPENAI_MODEL="gpt-test")
class AISearchNoKeyTests(TestCase):
    def test_box_is_hidden_when_no_key_is_set(self):
        response = self.client.get(reverse("home"))
        self.assertNotContains(response, FORM)


@override_settings(AI_SEARCH_ENABLED=True, OPENAI_API_KEY="sk-test", OPENAI_MODEL="gpt-test")
class AISearchSwitchedOnTests(TestCase):
    def test_box_is_shown_when_switched_on_with_a_key(self):
        response = self.client.get(reverse("home"))
        self.assertContains(response, FORM)