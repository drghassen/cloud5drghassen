import copy
import json
import unittest
from pathlib import Path

from export_validation_evidence import public_evidence

ROOT = Path(__file__).resolve().parents[2]


class ValidationWorkflowTest(unittest.TestCase):
    def test_wiring_and_separate_role(self):
        parent = (ROOT / '.github/workflows/terraform.yml').read_text(encoding='utf-8')
        job = parent.split('  validate-test:\n', 1)[1].split('\n  plan-prod:', 1)[0]
        self.assertIn('needs: apply-test', job)
        self.assertIn("if: needs.apply-test.result == 'success'", job)
        self.assertIn('uses: ./.github/workflows/test-validation.yml', job)
        workflow = (ROOT / '.github/workflows/test-validation.yml').read_text(encoding='utf-8')
        for token in ['workflow_call:', 'workflow_dispatch:', "github.ref == 'refs/heads/main'", 'environment: test-validation', 'role-session-name: terraform-test-validation', 'AWS_TERRAFORM_TEST_VALIDATION_ROLE_ARN', '--backup-days 1', 'terraform-state-test-${{ github.repository }}', 'path: ${{ runner.temp }}/test-validation-evidence.json']:
            self.assertIn(token, workflow)
        for forbidden in ['terraform apply', 'terraform destroy', 'AWS_TERRAFORM_TEST_APPLY_ROLE_ARN', 'continue-on-error', 'secrets: inherit']:
            self.assertNotIn(forbidden, workflow)

    def test_bootstrap_is_wired_in_ci_and_local_checks(self):
        for path in ['.github/workflows/terraform.yml', 'scripts/check.sh', 'scripts/check.ps1']:
            text = (ROOT / path).read_text(encoding='utf-8')
            self.assertIn('terraform -chdir=bootstrap/github-terraform-test-validation test', text)


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        self.raw = {'environment': 'test', 'region': 'eu-west-1', 'status': 'PASS',
                    'checks': [{'id': f'T{i:02d}', 'status': 'PASS', 'detail': 'secret'} for i in range(1, 13)]}

    def export(self, raw):
        return public_evidence(raw, 'a' * 40, '123', '1')

    def test_redacts_detail(self):
        self.assertNotIn('secret', json.dumps(self.export(self.raw)))

    def test_runtime_failure_and_preflight_failure(self):
        self.raw['checks'][0]['status'] = 'FAIL'
        self.raw['status'] = 'FAIL'
        self.assertEqual(self.export(self.raw)['status'], 'FAIL')
        self.raw['checks'] = [{'id': 'PRE', 'status': 'FAIL'}]
        self.assertEqual(self.export(self.raw)['status'], 'FAIL')

    def test_fail_closed(self):
        for change in ['missing', 'duplicate', 'mismatch', 'foreign', 'bad-status']:
            raw = copy.deepcopy(self.raw)
            if change == 'missing': raw['checks'].pop()
            elif change == 'duplicate': raw['checks'][0]['id'] = 'T02'
            elif change == 'mismatch': raw['status'] = 'FAIL'
            elif change == 'foreign': raw['checks'][0]['id'] = 'SECRET'
            else: raw['checks'][0]['status'] = 'secret'
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.export(raw)


if __name__ == '__main__':
    unittest.main()
