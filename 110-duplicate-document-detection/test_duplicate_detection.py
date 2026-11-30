"""
Automated unit tests for Project 110: AI-Powered Duplicate Document Detection System.
"""
import os
import shutil
import tempfile
import unittest

from detector import DuplicateDetectorService


class TestDuplicateDocumentDetection(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp()
        self.docs_dir = os.path.join(self.tmp_dir, "docs")
        os.makedirs(self.docs_dir, exist_ok=True)
        self.db_path = os.path.join(self.tmp_dir, "dup.db")
        self.svc = DuplicateDetectorService(db_path=self.db_path)

        self.f1 = os.path.join(self.docs_dir, "policy_v1.txt")
        self.f2 = os.path.join(self.docs_dir, "policy_v1_copy.txt")
        self.f3 = os.path.join(self.docs_dir, "policy_v2_edited.txt")
        self.f4 = os.path.join(self.docs_dir, "grocery_list.txt")

        base_text = (
            "Quarterly security compliance audit report covers access control policies, "
            "password rotation schedules, encryption standards, and incident response procedures."
        )
        near_text = (
            "Quarterly security compliance audit report covers access control policies, "
            "password rotation schedules, encryption standards, and updated incident response steps."
        )
        unrelated = "Bananas, apples, coffee beans, oat milk, sourdough bread, olive oil."

        for path, txt in (
            (self.f1, base_text),
            (self.f2, base_text),
            (self.f3, near_text),
            (self.f4, unrelated),
        ):
            with open(path, "w", encoding="utf-8") as f:
                f.write(txt)

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_exact_near_duplicate_clustering_and_no_auto_delete(self):
        entries = self.svc.ingest_directory(self.docs_dir)
        self.assertEqual(len(entries), 4)

        report = self.svc.analyze_documents(entries, similarity_threshold=0.65)
        self.assertEqual(len(report["exact_duplicates"]), 1)
        self.assertGreaterEqual(len(report["near_duplicates"]), 1)
        self.assertEqual(len(report["related_clusters"]), 1)
        self.assertEqual(report["related_clusters"][0]["count"], 3)

        # Ensure all source files remain untouched (no automatic deletion)
        for p in (self.f1, self.f2, self.f3, self.f4):
            self.assertTrue(os.path.exists(p))

        # Verify SQLite persistence and report export
        self.assertEqual(len(self.svc.list_runs()), 1)
        out_csv = self.svc.export_report(report, os.path.join(self.tmp_dir, "dups.csv"))
        out_json = self.svc.export_report(report, os.path.join(self.tmp_dir, "dups.json"))
        self.assertTrue(os.path.exists(out_csv))
        self.assertTrue(os.path.exists(out_json))


if __name__ == "__main__":
    unittest.main()
