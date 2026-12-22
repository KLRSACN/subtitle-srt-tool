import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

import video_to_subtitles as vts
import web_server


class FakeResponse:
    headers = {"X-Goog-Upload-URL": "https://upload.example.test/session"}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps({"state": "ACTIVE"}).encode()


class ApiKeyHeaderTests(unittest.TestCase):
    def capture(self, call):
        captured = {}

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["headers"] = {k.lower(): v for k, v in request.header_items()}
            return FakeResponse()

        with patch.object(vts.urllib.request, "urlopen", fake_urlopen):
            call()
        self.assertNotIn("secret-key", captured["url"])
        self.assertNotIn("key=", captured["url"])
        self.assertEqual(captured["headers"]["x-goog-api-key"], "secret-key")

    def test_request_json_uses_header(self):
        self.capture(lambda: vts.request_json("https://example.test/generate", "secret-key", {}))

    def test_upload_start_uses_header(self):
        with patch.object(Path, "stat") as stat:
            stat.return_value.st_size = 123
            self.capture(lambda: vts.start_resumable_upload(Path("input.mp4"), "secret-key", "video/mp4"))

    def test_get_file_uses_header(self):
        self.capture(lambda: vts.get_file("secret-key", "files/abc"))


class WebSecurityTests(unittest.TestCase):
    def test_token_required_when_configured(self):
        with patch.dict(os.environ, {"WEB_ACCESS_TOKEN": "correct"}):
            self.assertTrue(web_server.token_is_valid("correct"))
            self.assertFalse(web_server.token_is_valid("wrong"))
            self.assertFalse(web_server.token_is_valid(""))

    def test_rate_limiter_window(self):
        limiter = web_server.RateLimiter(2, 60)
        self.assertTrue(limiter.allow("1.2.3.4", now=100))
        self.assertTrue(limiter.allow("1.2.3.4", now=101))
        self.assertFalse(limiter.allow("1.2.3.4", now=102))
        self.assertTrue(limiter.allow("1.2.3.4", now=161))

    def test_upload_whitelist(self):
        self.assertEqual(web_server.validate_upload("../../movie.MP4", "video/mp4"), "movie.MP4")
        with self.assertRaises(vts.SubtitleError):
            web_server.validate_upload("payload.exe", "application/octet-stream")
        with self.assertRaises(vts.SubtitleError):
            web_server.validate_upload("movie.mp4", "text/html")
        self.assertEqual(web_server.safe_filename("..", "input.mp4"), "input.mp4")


if __name__ == "__main__":
    unittest.main()
