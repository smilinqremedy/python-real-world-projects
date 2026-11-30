"""
Automated unit tests for Project 106: AI-Powered Image Caption Generator.
"""
import os
import shutil
import tempfile
import unittest

from PIL import Image

from captioner import CAPTION_DISCLAIMER, ImageCaptionService, ImageValidationError


class TestImageCaptionGenerator(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmp_dir, "captions.db")
        self.service = ImageCaptionService(db_path=self.db_path, enable_hf=False)

        self.png_path = os.path.join(self.tmp_dir, "sample.png")
        img = Image.new("RGB", (320, 200), color=(40, 120, 220))
        img.save(self.png_path, format="PNG")

        self.jpg_path = os.path.join(self.tmp_dir, "sample.jpg")
        img.save(self.jpg_path, format="JPEG")

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_validates_png_and_jpeg_and_generates_caption(self):
        for p, expected_fmt in ((self.png_path, "PNG"), (self.jpg_path, "JPEG")):
            res = self.service.generate_caption(p)
            self.assertEqual(res.image_format, expected_fmt)
            self.assertEqual((res.width, res.height), (320, 200))
            self.assertIn("landscape", res.generated_caption)
            self.assertIn("blue", res.generated_caption)
            self.assertEqual(res.disclaimer, CAPTION_DISCLAIMER)

    def test_rejects_tiny_or_unsupported_files(self):
        tiny_path = os.path.join(self.tmp_dir, "tiny.png")
        Image.new("RGB", (10, 10)).save(tiny_path, format="PNG")
        with self.assertRaises(ImageValidationError):
            self.service.generate_caption(tiny_path)

        bmp_path = os.path.join(self.tmp_dir, "bad.bmp")
        Image.new("RGB", (100, 100)).save(bmp_path, format="BMP")
        with self.assertRaises(ImageValidationError):
            self.service.generate_caption(bmp_path)

        corrupt_path = os.path.join(self.tmp_dir, "corrupt.jpg")
        with open(corrupt_path, "wb") as f:
            f.write(b"not-a-real-image")
        with self.assertRaises(ImageValidationError):
            self.service.generate_caption(corrupt_path)

    def test_edit_history_and_export(self):
        res = self.service.generate_caption(self.png_path)
        rec_id = self.service.save_caption(res)
        self.service.update_caption(rec_id, "Blue sky background banner (human edited).")

        history = self.service.list_history()
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["edited_caption"], "Blue sky background banner (human edited).")

        for ext in ("json", "csv", "txt"):
            out_path = os.path.join(self.tmp_dir, f"export.{ext}")
            self.service.export_history(out_path, fmt=ext)
            self.assertTrue(os.path.exists(out_path))


if __name__ == "__main__":
    unittest.main()
