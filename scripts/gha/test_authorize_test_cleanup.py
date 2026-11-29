import copy
import unittest
from unittest.mock import patch

from authorize_test_cleanup import EXPECTED, check_scope, check_reviewed_cleanup


class ReviewedCleanupTest(unittest.TestCase):
    def setUp(self):
        self.commit = 'a' * 40
        self.digest = 'b' * 64
        self.plan = {'resource_changes': [
            {'mode': 'managed', 'address': a, 'change': {'actions': ['delete']}}
            for a in sorted(EXPECTED)]}
        self.env = {
            'GITHUB_ACTIONS': 'true', 'GITHUB_JOB': 'apply-test-cleanup',
            'GITHUB_EVENT_NAME': 'workflow_dispatch', 'GITHUB_REF': 'refs/heads/main',
            'GITHUB_REPOSITORY': 'drghassen/cloud5drghassen', 'GITHUB_RUN_ATTEMPT': '1',
            'GITHUB_RUN_ID': '123', 'PLAN_RUN_ID': '123',
            'GITHUB_SHA': self.commit, 'PLAN_COMMIT': self.commit, 'PLAN_SHA': self.digest,
            'DESTROY_ENABLED': 'true', 'CLEANUP_ENVIRONMENT': 'test',
            'CLEANUP_APPLY': 'true', 'CLEANUP_REQUESTED': 'true',
            'CLEANUP_VALIDATION_RESULT': 'success', 'CLEANUP_PLAN_RESULT': 'success',
        }

    def test_exact_topology(self):
        self.assertEqual(len(EXPECTED), 57)
        check_scope(self.plan)
        for mutation in ('missing', 'foreign', 'replace'):
            plan = copy.deepcopy(self.plan)
            if mutation == 'missing':
                plan['resource_changes'].pop()
            elif mutation == 'foreign':
                plan['resource_changes'][0]['address'] = 'module.bootstrap.aws_s3_bucket.state'
            else:
                plan['resource_changes'][0]['change']['actions'] = ['delete', 'create']
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                check_scope(plan)

    @patch('authorize_test_cleanup.validate_plan')
    def test_reviewed_context_uses_ownership_gate(self, gate):
        check_reviewed_cleanup(self.plan, self.commit, self.digest, self.env)
        gate.assert_called_once_with(self.plan, 'test', self.commit, self.digest,
            {'environment': 'test', 'commit': self.commit, 'sha256': self.digest,
             'addresses': sorted(EXPECTED)})
        gate.side_effect = ValueError('ownership failure')
        with self.assertRaises(ValueError):
            check_reviewed_cleanup(self.plan, self.commit, self.digest, self.env)

    @patch('authorize_test_cleanup.validate_plan')
    def test_invalid_context_fails_before_gate(self, gate):
        for key in self.env:
            env = dict(self.env)
            env[key] = 'invalid'
            with self.subTest(key=key), self.assertRaises(ValueError):
                check_reviewed_cleanup(self.plan, self.commit, self.digest, env)
        gate.assert_not_called()
