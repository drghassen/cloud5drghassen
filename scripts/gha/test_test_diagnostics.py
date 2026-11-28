import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
GIT_BASH = Path(r"C:\Program Files\Git\bin\bash.exe")
BASH = str(GIT_BASH) if GIT_BASH.exists() else shutil.which("bash")


@unittest.skipUnless(BASH, "bash is required")
class TestPrivateDiagnostics(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        aws = self.root / "aws"
        aws.write_text('''#!/usr/bin/env bash
set -eu
[[ "$1 $2" == "s3api put-object" && "$*" == *"--server-side-encryption AES256"* && "$*" == *"--if-none-match *"* && "$*" == *"--expected-bucket-owner 326553917564"* ]] || exit 5
printf '%s\\n' "$*" >> "$CALL_LOG"
[[ "${FAIL_UPLOAD:-}" != "$6" ]] || { echo 'PRIVATE AWS SECRET' >&2; exit 1; }
printf '%s\\n' "${VERSION_ID:-v1}"
''', encoding="utf-8")
        aws.chmod(0o755)
        command = self.root / "terraform"
        command.write_text('#!/usr/bin/env bash\nprintf "PRIVATE COMMAND SECRET\\n"\nprintf "command\\n" >> "$COMMAND_LOG"\nexit "${COMMAND_STATUS:-0}"\n', encoding="utf-8")
        command.chmod(0o755)
        self.env = {**os.environ, "PATH": str(self.root) + os.pathsep + os.environ["PATH"],
                    "RUNNER_TEMP": str(self.root), "GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "1",
                    "STATE_BUCKET": "cloud5-terraform-drghassen-state-326553917564",
                    "CALL_LOG": str(self.root / "calls"), "COMMAND_LOG": str(self.root / "commands")}

    def run_helper(self, operation, **values):
        args = [BASH, str(ROOT / "scripts/gha/test_diagnostics.sh"), operation]
        if operation != "preflight":
            args += [BASH, str(self.root / "terraform")]
        return subprocess.run(args, cwd=self.root, env={**self.env, **values}, capture_output=True, text=True)

    def test_preflight_failures_block(self):
        result = self.run_helper("preflight", VERSION_ID="None")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.root / "commands").exists())
        self.assertNotIn("SECRET", result.stdout + result.stderr)

    def test_gate_and_upload_fail_closed_without_leaking(self):
        self.assertEqual(self.run_helper("preflight").returncode, 0)
        result = self.run_helper("gate", COMMAND_STATUS="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("PRIVATE", result.stdout + result.stderr)
        result = self.run_helper("gate", FAIL_UPLOAD="cloud5/ci-diagnostics/v1/test/123/1/gate.log")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("SECRET", result.stdout + result.stderr)

    def test_apply_failure_or_upload_failure_demands_reconciliation(self):
        self.assertEqual(self.run_helper("preflight").returncode, 0)
        for values in ({"COMMAND_STATUS": "1"}, {"FAIL_UPLOAD": "cloud5/ci-diagnostics/v1/test/123/1/apply.log"}):
            result = self.run_helper("apply", **values)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("reconcile", result.stderr)
            self.assertNotIn("SECRET", result.stdout + result.stderr)
        self.assertEqual((self.root / "commands").read_text().splitlines(), ["command", "command"])

    def test_rerun_rejected_before_aws(self):
        self.assertNotEqual(self.run_helper("preflight", GITHUB_RUN_ATTEMPT="2").returncode, 0)
        self.assertFalse((self.root / "calls").exists())
