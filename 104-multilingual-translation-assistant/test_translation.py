"""
Automated unit tests for Project 104: AI-Powered Multilingual Text Translation Assistant.
"""
import os
import shutil
import tempfile
import unittest

from storage import TranslationHistoryStore
from translator import ACCURACY_DISCLAIMER, MAX_INPUT_CHARS, TranslationEngine, TranslationError


class TestMultilingualTranslation(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmp_dir, "history.db")
        self.engine = TranslationEngine(enable_hf=False)
        self.store = TranslationHistoryStore(db_path=self.db_path)

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_empty_and_excessively_long_input_rejected(self):
        with self.assertRaises(TranslationError):
            self.engine.translate("   ", source_lang="en", target_lang="es")

        too_long = "a" * (MAX_INPUT_CHARS + 1)
        with self.assertRaises(TranslationError):
            self.engine.translate(too_long, source_lang="en", target_lang="es")

    def test_language_detection_and_paragraph_preservation(self):
        text = "Good morning friend.\n\nThank you for the important message."
        res = self.engine.translate(text, source_lang="auto", target_lang="fr")

        self.assertEqual(res.detected_language, "en")
        self.assertEqual(res.paragraph_count, 2)
        self.assertIn("\n\n", res.translated_text)
        self.assertIn("Bonjour", res.translated_text)
        self.assertIn("Merci", res.translated_text)
        self.assertEqual(res.disclaimer, ACCURACY_DISCLAIMER)

    def test_history_storage_and_export(self):
        res = self.engine.translate("Hello world", source_lang="en", target_lang="es")
        row_id = self.store.save_record(
            res.source_language,
            res.detected_language,
            res.target_language,
            res.original_text,
            res.translated_text,
            res.backend_used,
        )
        self.assertGreater(row_id, 0)
        history = self.store.list_history()
        self.assertEqual(len(history), 1)
        self.assertIn("Hola", history[0]["translated_text"])

        txt_out = self.store.export_translation(res.translated_text, os.path.join(self.tmp_dir, "out.txt"))
        json_out = self.store.export_translation(res.translated_text, os.path.join(self.tmp_dir, "out.json"))
        self.assertTrue(os.path.exists(txt_out))
        self.assertTrue(os.path.exists(json_out))


if __name__ == "__main__":
    unittest.main()
