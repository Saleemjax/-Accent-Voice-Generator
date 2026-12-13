import os
import unittest
from unittest.mock import AsyncMock, patch

import app as app_module


class VersionedApiTests(unittest.TestCase):
    def setUp(self):
        self.client = app_module.app.test_client()
        self.environment = patch.dict(
            os.environ,
            {
                "ACCENT_API_KEY_1": "test-key-one",
                "ACCENT_API_KEY_2": "test-key-two",
            },
        )
        self.environment.start()
        with app_module.api_usage_lock:
            for usage in app_module.api_usage.values():
                for metric in usage:
                    usage[metric] = 0

    def tearDown(self):
        self.environment.stop()

    def test_health_is_public_and_returns_version(self):
        response = self.client.get("/api/v1/health")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"status": "ok", "version": "1.0"})

    def test_homepage_download_link_has_mp3_filename(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'id="downloadButton" download="speech.mp3"', response.data)

    def test_key_one_authenticates(self):
        response = self.client.get(
            "/api/v1/voices", headers={"X-API-Key": "test-key-one"}
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["voices"])
        self.assertEqual(app_module.api_usage["key_1"]["requests"], 1)

    def test_key_two_authenticates_and_usage_is_separate(self):
        response = self.client.get(
            "/api/v1/usage", headers={"X-API-Key": "test-key-two"}
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["key_id"], "key_2")
        self.assertEqual(response.get_json()["usage"]["requests"], 1)
        self.assertEqual(app_module.api_usage["key_1"]["requests"], 0)

    def test_missing_invalid_and_empty_keys_are_rejected(self):
        for headers in ({}, {"X-API-Key": "incorrect"}, {"X-API-Key": ""}):
            with self.subTest(headers=headers):
                response = self.client.get("/api/v1/voices", headers=headers)
                self.assertEqual(response.status_code, 401)

    def test_empty_text_is_rejected(self):
        response = self.client.post(
            "/api/v1/tts",
            headers={"X-API-Key": "test-key-one"},
            json={"text": "  ", "voice_id": "en-US-JennyNeural"},
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("Text", response.get_json()["error"])

    def test_valid_tts_returns_mp3_without_external_request(self):
        with patch.object(
            app_module.tts_engine,
            "process_tts_request",
            new_callable=AsyncMock,
            return_value=b"mock-mp3",
        ) as synthesize:
            response = self.client.post(
                "/api/v1/tts",
                headers={"X-API-Key": "test-key-two"},
                json={
                    "text": "Hello from the API.",
                    "voice_id": "en-US-JennyNeural",
                    "rate": 5,
                    "pitch": -2,
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "audio/mpeg")
        self.assertEqual(response.data, b"mock-mp3")
        synthesize.assert_awaited_once()
        self.assertEqual(
            app_module.api_usage["key_2"]["characters_generated"],
            len("Hello from the API."),
        )

    def test_unsupported_voice_is_rejected(self):
        response = self.client.post(
            "/api/v1/tts",
            headers={"X-API-Key": "test-key-one"},
            json={"text": "Hello", "voice_id": "unsupported-voice"},
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("Unsupported", response.get_json()["error"])

    def test_generation_error_does_not_expose_exception_details(self):
        with patch.object(
            app_module.tts_engine,
            "process_tts_request",
            new_callable=AsyncMock,
            side_effect=RuntimeError("private engine detail"),
        ):
            response = self.client.post(
                "/api/v1/tts",
                headers={"X-API-Key": "test-key-one"},
                json={"text": "Hello", "voice_id": "en-US-JennyNeural"},
            )

        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.get_json(), {"error": "Speech generation failed."})
        self.assertNotIn(b"private engine detail", response.data)
        self.assertEqual(app_module.api_usage["key_1"]["generation_errors"], 1)

    def test_malformed_json_is_rejected(self):
        response = self.client.post(
            "/api/v1/tts",
            headers={
                "X-API-Key": "test-key-one",
                "Content-Type": "application/json",
            },
            data="{",
        )

        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
