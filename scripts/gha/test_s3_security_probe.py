import unittest
import json
import contextlib
import io
import os
import subprocess
import tempfile
from unittest.mock import patch
from pathlib import Path

import s3_security_probe as probe
from s3_security_probe import classify, valid_version


class ProbeTests(unittest.TestCase):
    def test_only_explicit_authorization_errors_are_denials(self):
        for code in ("NoSuchKey", "NoSuchVersion", "ExpiredToken", "InvalidAccessKeyId", "RequestTimeout", "NoSuchBucket"):
            message = f"An error occurred ({code}) when calling the GetObject operation: failed"
            self.assertEqual(classify(1, message, "DENY"), ("ERROR", code, "ERROR"))
        for message in ("network unreachable", "Unable to locate credentials", "AccessDenied", "", "invalid arguments"):
            self.assertEqual(classify(1, message, "DENY"), ("ERROR", "UnknownError", "ERROR"))

    def test_denial_and_unexpected_success(self):
        denial = "An error occurred (AccessDenied) when calling the GetObject operation: Access Denied"
        self.assertEqual(classify(1, denial, "DENY"), ("DENY", "AccessDenied", "PASS"))
        self.assertEqual(classify(1, denial, "ALLOW"), ("DENY", "AccessDenied", "FAIL"))
        self.assertEqual(classify(0, "", "DENY"), ("ALLOW", "-", "FAIL"))
        self.assertEqual(classify(0, "", "ALLOW"), ("ALLOW", "-", "PASS"))

    def test_version_validation(self):
        for value in ("", "null", "None", "a\nb", "`x`", "x" * 1025):
            self.assertFalse(valid_version(value))
        self.assertTrue(valid_version("A+123/abc=="))

    def test_workflow_security_contract(self):
        text = (Path(__file__).resolve().parents[2] / ".github/workflows/s3-security-validation.yml").read_text(encoding="utf-8")
        self.assertEqual(text.count("github.ref == 'refs/heads/main'"), 4)
        self.assertEqual(text.count("id-token: write"), 4)
        self.assertIn("workflow_dispatch:", text)
        self.assertNotIn("pull_request:", text)
        self.assertNotIn("inline-session-policy", text)
        self.assertNotIn("terraform apply", text)
        for env in ("test-plan", "test", "dev"):
            self.assertIn(f"environment: {env}\n", text)
        self.assertEqual(text.count("Reject reruns before AWS access"), 4)
        self.assertEqual(text.count("role-session-name: cloud5-s3-${{ github.run_id }}-${{ github.run_attempt }}"), 4)

    def run_stage(self, stage, *, create_fails=False, list_allowed=False, bad_identity=False, bad_session=False, attempt="1", delete_allowed=False):
        calls = []
        denial = "An error occurred (AccessDenied) when calling the GetObject operation: Access Denied"
        role = probe.ROLES[stage]

        def fake_aws(*args):
            calls.append(args)
            if args[0] == "sts":
                arn = f"arn:aws:sts::{probe.ACCOUNT}:assumed-role/cloud5-infra-{role.split('-')[0]}-github-terraform-{role.split('-')[1]}/cloud5-s3-123-1"
                if bad_session:
                    arn += "-wrong"
                return subprocess.CompletedProcess(args, 0, json.dumps({"Account": "000000000000" if bad_identity else probe.ACCOUNT, "Arn": arn}), "")
            op = args[1]
            if op == "list-objects-v2":
                return subprocess.CompletedProcess(args, 0 if list_allowed else 1, "{}", denial)
            if op == "put-object":
                key = args[args.index("--key") + 1]
                if key.endswith("/synthetic") and not create_fails:
                    return subprocess.CompletedProcess(args, 0, '{"VersionId":"object-version"}', "")
                return subprocess.CompletedProcess(args, 1, "", denial)
            if op == "get-object" and "--version-id" in args and stage == "test-apply" and "ci-plans" in args[args.index("--key") + 1]:
                Path(args[args.index("--version-id") + 2]).write_bytes(probe.BODY)
                return subprocess.CompletedProcess(args, 0, "{}", "")
            if op == "delete-object" and delete_allowed:
                return subprocess.CompletedProcess(args, 0, '{"VersionId":"marker-version"}', "")
            return subprocess.CompletedProcess(args, 1, "", denial)

        with tempfile.TemporaryDirectory() as temp:
            summary = Path(temp) / "summary"
            output = Path(temp) / "output"
            env = {"GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": attempt, "GITHUB_OUTPUT": str(output), "GITHUB_STEP_SUMMARY": str(summary), "PLAN_VERSION": "plan-version", "DIAG_VERSION": "diag-version"}
            with patch.dict(os.environ, env), patch.object(probe.sys, "argv", ["probe", stage]), patch.object(probe, "aws", side_effect=fake_aws), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                try:
                    status = probe.main()
                except ValueError:
                    status = 1
            return status, calls, summary.read_text() if summary.exists() else "", output.read_text() if output.exists() else ""

    def test_prerequisite_failure_blocks_dependent_reads(self):
        status, calls, summary, _ = self.run_stage("plan-create", create_fails=True)
        self.assertEqual(status, 1)
        self.assertFalse(any(len(c) > 1 and c[1] == "get-object" for c in calls))
        self.assertIn("P02-version | test-plan | prerequisite | EXECUTED | BLOCKED", summary)
        status, calls, summary, _ = self.run_stage("test-apply", create_fails=True)
        self.assertEqual(status, 1)
        self.assertIn("A04 | test-apply | prerequisite | EXECUTED | BLOCKED", summary)
        self.assertFalse(any(len(c) > 1 and c[1] == "delete-object" for c in calls))

    def test_list_denial_required_and_no_pagination(self):
        status, calls, summary, _ = self.run_stage("dev-apply")
        self.assertEqual(status, 0)
        self.assertIn("L-dev | dev-apply | list-objects-v2 | DENY | DENY | AccessDenied | PASS", summary)
        self.assertTrue(all("--no-paginate" in c and c[c.index("--max-keys") + 1] == "1" for c in calls if len(c) > 1 and c[1] == "list-objects-v2"))
        status, _, summary, _ = self.run_stage("dev-apply", list_allowed=True)
        self.assertEqual(status, 1)
        self.assertIn("DENY | ALLOW | - | FAIL", summary)

    def test_identity_and_attempt_fail_before_s3(self):
        status, calls, _, _ = self.run_stage("dev-apply", bad_identity=True)
        self.assertEqual(status, 1)
        self.assertEqual(len(calls), 1)
        status, calls, _, _ = self.run_stage("dev-apply", bad_session=True)
        self.assertEqual(status, 1)
        self.assertEqual(len(calls), 1)
        status, calls, _, _ = self.run_stage("dev-apply", attempt="2")
        self.assertEqual(status, 1)
        self.assertEqual(calls, [])

    def test_wrong_sse_and_version_evidence(self):
        status, calls, summary, output = self.run_stage("test-apply", delete_allowed=True)
        self.assertEqual(status, 1)
        kms = [c for c in calls if len(c) > 1 and c[1] == "put-object" and "aws:kms" in c]
        self.assertEqual(len(kms), 1)
        self.assertIn("A03-kms | test-apply | put-object | DENY | DENY | AccessDenied | PASS", summary)
        self.assertIn("version `object-version`", summary)
        self.assertIn("version `marker-version`", summary)
        self.assertIn("diag_version=object-version", output)


if __name__ == "__main__":
    unittest.main()
