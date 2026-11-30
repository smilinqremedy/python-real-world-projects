"""
Automated unit tests for Project 109: AI-Powered Website Accessibility Auditor.
Covers HTML accessibility checks and SSRF protection against localhost & private IPs.
"""
import os
import shutil
import tempfile
import unittest

from auditor import (
    ACCESSIBILITY_DISCLAIMER,
    TargetValidationError,
    audit_html,
    load_local_html,
    validate_public_url,
)


class TestWebsiteAccessibilityAuditor(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_detects_missing_alt_labels_headings_and_lang(self):
        bad_html = """
        <html>
          <head></head>
          <body>
            <h1>Main</h1>
            <h3>Skipped H2</h3>
            <img src="logo.png">
            <form>
              <input type="text" name="username">
              <button></button>
            </form>
            <a href="/docs">click here</a>
          </body>
        </html>
        """
        report = audit_html(bad_html, source_label="bad.html")
        rules = {issue["rule_id"] for issue in report["issues"]}
        self.assertIn("A11Y-LANG", rules)
        self.assertIn("A11Y-TITLE", rules)
        self.assertIn("A11Y-MAIN", rules)
        self.assertIn("A11Y-HEADING-SKIP", rules)
        self.assertIn("A11Y-IMG-ALT", rules)
        self.assertIn("A11Y-FORM-LABEL", rules)
        self.assertIn("A11Y-BUTTON-EMPTY", rules)
        self.assertIn("A11Y-LINK-VAGUE", rules)
        self.assertEqual(report["disclaimer"], ACCESSIBILITY_DISCLAIMER)

    def test_clean_semantic_html_passes_automated_checks(self):
        good_html = """
        <!DOCTYPE html>
        <html lang="en">
          <head><title>Accessible Portal</title></head>
          <body>
            <main>
              <h1>Account Settings</h1>
              <h2>Profile</h2>
              <img src="avatar.png" alt="User profile avatar">
              <form>
                <label for="email">Email Address</label>
                <input id="email" type="email" name="email">
                <button type="submit">Save Changes</button>
              </form>
              <a href="/help">Read account security guide</a>
            </main>
          </body>
        </html>
        """
        path = os.path.join(self.tmp_dir, "clean.html")
        with open(path, "w", encoding="utf-8") as f:
            f.write(good_html)
        loaded = load_local_html(path)
        report = audit_html(loaded, source_label=path)
        self.assertEqual(report["summary"]["total_issues"], 0)
        self.assertEqual(report["automated_score"], 100)

    def test_ssrf_blocks_localhost_private_and_metadata_ips(self):
        blocked_targets = [
            "http://localhost:8000/admin",
            "http://127.0.0.1/secret",
            "http://[::1]/",
            "http://10.0.0.5/internal",
            "http://172.16.0.10/status",
            "http://192.168.1.1/",
            "http://169.254.169.254/latest/meta-data/",
            "file:///etc/passwd",
            "http://internal.local/api",
        ]
        for url in blocked_targets:
            with self.assertRaises(TargetValidationError, msg=f"Should have blocked {url}"):
                validate_public_url(url)

        # Simulate DNS resolution returning a private IP (DNS rebinding protection)
        def fake_internal_dns(host, port):
            return [(2, 1, 6, "", ("10.20.30.40", 0))]

        with self.assertRaises(TargetValidationError):
            validate_public_url("https://rebind.example.com", resolver=fake_internal_dns)

        # Simulate authorized public IP + domain allowlist
        def fake_public_dns(host, port):
            return [(2, 1, 6, "", ("93.184.216.34", 0))]

        safe = validate_public_url(
            "https://example.com/page",
            allowed_domains={"example.com"},
            resolver=fake_public_dns,
        )
        self.assertEqual(safe, "https://example.com/page")


if __name__ == "__main__":
    unittest.main()
