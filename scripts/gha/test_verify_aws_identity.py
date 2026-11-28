import json
import subprocess
import unittest
from unittest.mock import patch

import verify_aws_identity as verifier


class IdentityTest(unittest.TestCase):
    def test_exact_account_role_and_session_required(self):
        identity = {"Account": verifier.ACCOUNT, "Arn": f"arn:aws:sts::{verifier.ACCOUNT}:assumed-role/cloud5-infra-test-github-terraform-plan/terraform-test-plan"}
        self.assertTrue(verifier.valid_identity(identity, "test", "plan"))
        for changed in ({**identity, "Account": "000000000000"}, {**identity, "Arn": identity["Arn"] + "-other"}, {**identity, "Arn": identity["Arn"].replace("test-github", "dev-github")}, {}, None):
            self.assertFalse(verifier.valid_identity(changed, "test", "plan"))
        self.assertFalse(verifier.valid_identity(identity, "other", "plan"))

    @patch("verify_aws_identity.subprocess.run")
    def test_execution_rejects_bad_responses_and_aws_errors(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, json.dumps({"Account": verifier.ACCOUNT, "Arn": "unexpected"}), "")
        self.assertEqual(verifier.main(["test", "plan"]), 1)
        run.return_value = subprocess.CompletedProcess([], 0, "invalid json", "")
        self.assertEqual(verifier.main(["test", "plan"]), 1)
        run.side_effect = subprocess.CalledProcessError(1, "aws")
        self.assertEqual(verifier.main(["test", "plan"]), 1)


if __name__ == "__main__":
    unittest.main()
