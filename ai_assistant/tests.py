from types import SimpleNamespace
from unittest.mock import patch

from django.test import override_settings

from openai import OpenAIError

from .schemas import SearchIntent
from .services import (
    SearchConfigurationError,
    SearchInterpretationError,
    interpret_search_request,
)

from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from .models import AISearchRateLimit
from .rate_limit import (
    AI_SEARCH_LIMIT,
    consume_ai_search_slot,
    hash_ip_address,
)


class AISearchRateLimitTests(TestCase):

    def test_first_five_requests_are_allowed(self):
        for _ in range(AI_SEARCH_LIMIT):
            self.assertTrue(
                consume_ai_search_slot("192.0.2.10")
            )

        self.assertEqual(
            AISearchRateLimit.objects.count(),
            1,
        )

    def test_sixth_request_is_blocked(self):
        for _ in range(AI_SEARCH_LIMIT):
            consume_ai_search_slot("192.0.2.11")

        self.assertFalse(
            consume_ai_search_slot("192.0.2.11")
        )

    def test_different_ips_have_separate_limits(self):
        for _ in range(AI_SEARCH_LIMIT):
            consume_ai_search_slot("192.0.2.12")

        self.assertTrue(
            consume_ai_search_slot("192.0.2.13")
        )

    def test_expired_window_resets_counter(self):
        consume_ai_search_slot("192.0.2.14")

        record = AISearchRateLimit.objects.get()

        record.window_start = (
            timezone.now() - timedelta(seconds=61)
        )
        record.request_count = AI_SEARCH_LIMIT
        record.save()

        self.assertTrue(
            consume_ai_search_slot("192.0.2.14")
        )

        record.refresh_from_db()

        self.assertEqual(record.request_count, 1)

    def test_ip_is_stored_as_hash(self):
        address = "192.0.2.15"

        consume_ai_search_slot(address)

        record = AISearchRateLimit.objects.get()

        self.assertEqual(
            record.ip_hash,
            hash_ip_address(address),
        )

        self.assertNotEqual(record.ip_hash, address)


class AISearchServiceTests(TestCase):

    def setUp(self):
        self.valid_intent = SearchIntent(
            query="Samsung",
            listing_type="product",
            category=None,
            state=None,
            location="Zaria",
            min_price=None,
            max_price=200000,
            condition="used",
            sort="newest",
            language="en",
        )

    @override_settings(
        OPENAI_API_KEY="test-key",
        OPENAI_MODEL="test-model",
    )
    @patch("ai_assistant.services.OpenAI")
    def test_english_search_returns_structured_intent(
        self, mock_openai
    ):
        mock_client = mock_openai.return_value
        mock_client.responses.parse.return_value = SimpleNamespace(
            status="completed",
            output_parsed=self.valid_intent,
        )

        result = interpret_search_request(
            "Find a used Samsung phone in Zaria under 200000 naira"
        )

        self.assertEqual(result.query, "Samsung")
        self.assertEqual(result.listing_type, "product")
        self.assertEqual(result.location, "Zaria")
        self.assertEqual(result.max_price, 200000)

    @override_settings(
        OPENAI_API_KEY="test-key",
        OPENAI_MODEL="test-model",
    )
    @patch("ai_assistant.services.OpenAI")
    def test_hausa_search_is_sent_to_ai(
        self, mock_openai
    ):
        hausa_intent = self.valid_intent.model_copy(
            update={"language": "ha"}
        )

        mock_client = mock_openai.return_value
        mock_client.responses.parse.return_value = SimpleNamespace(
            status="completed",
            output_parsed=hausa_intent,
        )

        result = interpret_search_request(
            "Ina neman waya Samsung a Zaria kasa da 200000"
        )

        self.assertEqual(result.language, "ha")
        self.assertEqual(result.query, "Samsung")

        mock_client.responses.parse.assert_called_once()

    @override_settings(
        OPENAI_API_KEY="",
        OPENAI_MODEL="test-model",
    )
    def test_missing_api_key_raises_configuration_error(self):
        with self.assertRaises(SearchConfigurationError):
            interpret_search_request("Find a phone")

    @override_settings(
        OPENAI_API_KEY="test-key",
        OPENAI_MODEL="test-model",
    )
    @patch("ai_assistant.services.OpenAI")
    def test_incomplete_response_is_rejected(
        self, mock_openai
    ):
        mock_client = mock_openai.return_value
        mock_client.responses.parse.return_value = SimpleNamespace(
            status="incomplete",
            output_parsed=None,
        )

        with self.assertRaises(SearchInterpretationError):
            interpret_search_request("Find a phone")

    @override_settings(
        OPENAI_API_KEY="test-key",
        OPENAI_MODEL="test-model",
    )
    @patch("ai_assistant.services.OpenAI")
    def test_api_error_is_handled(
        self, mock_openai
    ):
        mock_openai.return_value.responses.parse.side_effect = (
            OpenAIError("Simulated API failure")
        )

        with self.assertRaises(SearchInterpretationError):
            interpret_search_request("Find a phone")

    @override_settings(
        OPENAI_API_KEY="test-key",
        OPENAI_MODEL="test-model",
    )
    @patch("ai_assistant.services.OpenAI")
    def test_empty_ai_output_is_rejected(
        self, mock_openai
    ):
        mock_client = mock_openai.return_value
        mock_client.responses.parse.return_value = SimpleNamespace(
            status="completed",
            output_parsed=None,
        )

        with self.assertRaises(SearchInterpretationError):
            interpret_search_request("Find a phone")

    @override_settings(
        OPENAI_API_KEY="test-key",
        OPENAI_MODEL="test-model",
    )
    def test_empty_user_search_is_rejected(self):
        with self.assertRaises(SearchInterpretationError):
            interpret_search_request("   ")

    @override_settings(
        OPENAI_API_KEY="test-key",
        OPENAI_MODEL="test-model",
    )
    def test_search_over_300_characters_is_rejected(self):
        with self.assertRaises(SearchInterpretationError):
            interpret_search_request("a" * 301)

