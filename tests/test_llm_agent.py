import io
import json
import os
import ssl
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from utils.llm_agent import GROQ_CHAT_URL, GroqClient


class GroqClientTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, {"GROQ_API_KEY": "test-only"}, clear=True)
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def test_certificate_failure_has_specific_message(self):
        error = URLError(ssl.SSLCertVerificationError("certificate verification failed"))
        with patch("utils.llm_agent.urlopen", side_effect=error):
            result = GroqClient().answer("What changed?", {"total_cents": 100})
        self.assertIn("HTTPS certificate", result.error)

    def test_provider_failures_suggest_recovery_without_exposing_response_body(self):
        for status, code, expected in (
            (401, "invalid_api_key", "GROQ_API_KEY"),
            (403, None, "GROQ_MODEL"),
            (429, None, "rate limit"),
            (400, "context_length_exceeded", "too large"),
        ):
            with self.subTest(status=status):
                body = io.BytesIO(json.dumps({"error": {"code": code, "message": "private detail"}}).encode())
                error = HTTPError(GROQ_CHAT_URL, status, "provider error", {}, body)
                with patch("utils.llm_agent.urlopen", side_effect=error):
                    result = GroqClient().answer("What changed?", {"total_cents": 100})
                self.assertIn(expected, result.error)
                self.assertNotIn("private detail", result.error)

    def test_success_and_empty_response(self):
        for content, answer in ((" Spending rose. ", "Spending rose."), (" ", None)):
            with self.subTest(content=content):
                body = io.BytesIO(json.dumps({"choices": [{"message": {"content": content}}]}).encode())
                with patch("utils.llm_agent.urlopen", return_value=body):
                    result = GroqClient().answer("What changed?", {"total_cents": 100})
                self.assertEqual(result.answer, answer)
                if answer is None:
                    self.assertIn("no answer", result.error)
