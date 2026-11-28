"""Static contract for lifecycle metadata not exposed as a Terraform test value."""
import re
import unittest
from pathlib import Path


class KmsBootstrapContractTest(unittest.TestCase):
    def test_key_has_prevent_destroy(self):
        root = Path(__file__).resolve().parents[2]
        config = (root / "bootstrap/kms-test-alerts/main.tf").read_text(encoding="utf-8")
        key = config.split('resource "aws_kms_key" "alerts" {', 1)[1].split('\nresource "aws_kms_alias"', 1)[0]
        self.assertRegex(key, r"(?s)lifecycle\s*\{\s*prevent_destroy\s*=\s*true\s*\}")
        self.assertEqual(re.findall(r'(?m)^resource\s+"([^"]+)"\s+"([^"]+)"', config), [("aws_kms_key", "alerts"), ("aws_kms_alias", "alerts")])

    def test_bootstrap_is_in_local_and_ci_checks(self):
        root = Path(__file__).resolve().parents[2]
        for name in ("scripts/check.ps1", "scripts/check.sh", ".github/workflows/terraform.yml"):
            text = (root / name).read_text(encoding="utf-8").replace("\\", "/")
            self.assertIn("bootstrap/kms-test-alerts", text)
            self.assertRegex(text, r"terraform[^\n]*-chdir=bootstrap/kms-test-alerts[^\n]*\btest\b")


if __name__ == "__main__":
    unittest.main()
