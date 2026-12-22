import io
import tempfile
import unittest
from pathlib import Path

from video_to_subtitles import validate_srt
from web_server import parse_multipart


GOOD = "1\n00:00:00,000 --> 00:00:02,000\n你好\n\n2\n00:00:02,000 --> 00:00:04,500\n世界\n"


class ValidateSrtTests(unittest.TestCase):
    def test_good_srt_has_no_warnings(self):
        self.assertEqual(validate_srt(GOOD), [])

    def test_overlap_numbering_and_empty_text(self):
        bad = "1\n00:00:00,000 --> 00:00:03,000\n你好\n\n3\n00:00:02,000 --> 00:00:04,000\n \n"
        warnings = validate_srt(bad)
        self.assertTrue(any("numbering" in w for w in warnings))
        self.assertTrue(any("overlaps" in w for w in warnings))
        self.assertTrue(any("empty" in w for w in warnings))

    def test_end_before_start_and_bad_timestamp(self):
        bad = "1\n00:00:03,000 --> 00:00:01,000\n倒退\n\n2\nnot-a-time\n壞掉\n"
        warnings = validate_srt(bad)
        self.assertTrue(any("not after" in w for w in warnings))
        self.assertTrue(any("not standard" in w for w in warnings))

    def test_empty_srt(self):
        self.assertTrue(validate_srt("  \n"))


class MultipartTests(unittest.TestCase):
    def test_fields_and_spooled_file(self):
        boundary = "----testboundary"
        body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="mode"\r\n\r\n'
            "song\r\n"
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="media"; filename="clip.mp4"\r\n'
            "Content-Type: video/mp4\r\n\r\n"
        ).encode() + b"\x00\x01video-bytes\r\n--not-the-boundary\r\n" + (
            f"\r\n--{boundary}--\r\n"
        ).encode()
        with tempfile.TemporaryDirectory() as tmp:
            fields, media = parse_multipart(
                io.BytesIO(body),
                f"multipart/form-data; boundary={boundary}",
                len(body),
                Path(tmp),
            )
            self.assertEqual(fields["mode"], "song")
            self.assertEqual(media["filename"], "clip.mp4")
            self.assertEqual(media["content_type"], "video/mp4")
            self.assertEqual(
                media["path"].read_bytes(),
                b"\x00\x01video-bytes\r\n--not-the-boundary\r\n",
            )


if __name__ == "__main__":
    unittest.main()
