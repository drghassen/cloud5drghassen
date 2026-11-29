import unittest
from pathlib import Path
from check_test_destroy import destruction_addresses, check_approval


class ControlledDestroyTest(unittest.TestCase):
    def test_scope(self):
        item = {'mode': 'managed', 'address': 'module.network.aws_vpc.this', 'change': {'actions': ['delete']}}
        self.assertEqual(destruction_addresses({'resource_changes': [item]}), {item['address']})
        for action in (['create'], ['update'], ['delete', 'create'], ['no-op']):
            with self.subTest(action=action), self.assertRaises(ValueError):
                destruction_addresses({'resource_changes': [{**item, 'change': {'actions': action}}]})
        for rows in ([], [item, item], [{**item, 'previous_address': 'old'}]):
            with self.assertRaises(ValueError):
                destruction_addresses({'resource_changes': rows})

    def test_exact_approval(self):
        commit, digest, addresses = 'a' * 40, 'b' * 64, {'one', 'two'}
        valid = {'environment': 'test', 'commit': commit, 'sha256': digest, 'addresses': sorted(addresses)}
        check_approval(valid, commit, digest, addresses)
        for updates in ({'environment': 'prod'}, {'commit': 'c' * 40}, {'sha256': 'd' * 64}, {'addresses': ['one']}, {'addresses': ['one', 'two', 'three']}, {'addresses': ['one', 'one']}):
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                check_approval({**valid, **updates}, commit, digest, addresses)

    def test_workflow_destroy_wiring(self):
        workflow = (Path(__file__).resolve().parents[2] / '.github/workflows/terraform.yml').read_text(encoding='utf-8')
        plan = workflow.split('  plan-test:\n', 1)[1].split('  apply-test:\n', 1)[0]
        apply = workflow.split('  apply-test:\n', 1)[1].split('  validate-test:\n', 1)[0]
        self.assertIn('args+=(-destroy)', plan)
        self.assertLess(plan.index('check_test_destroy.py'), plan.index('name: Store encrypted plan privately (test)'))
        self.assertIn("inputs.environment == 'test-destroy' && inputs.apply && vars.TERRAFORM_TEST_DESTROY_ENABLED == 'true'", apply)
        self.assertIn('environment: test\n', apply)
        self.assertLess(apply.index('--require-approval'), apply.index('check_plan_ownership.py'))
        self.assertLess(apply.index('check_plan_ownership.py'), apply.index('sha256sum --check'))
        self.assertLess(apply.index('sha256sum --check'), apply.index('terraform -chdir=environments/test apply'))
        self.assertLess(apply.index('terraform -chdir=environments/test apply'), apply.index('state list'))
        self.assertIn("if: needs.apply-test.result == 'success' && inputs.environment == 'test'", workflow)

    def test_post_validation_cleanup_wiring(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / '.github/workflows/terraform.yml').read_text(encoding='utf-8')
        plan = workflow.split('  plan-test-cleanup:\n', 1)[1].split('  apply-test-cleanup:\n', 1)[0]
        apply = workflow.split('  apply-test-cleanup:\n', 1)[1].split('  plan-prod:\n', 1)[0]
        self.assertIn('needs: validate-test', plan)
        self.assertIn("needs.validate-test.result == 'success'", plan)
        self.assertIn('needs: [plan-test-cleanup, validate-test]', apply)
        self.assertIn("needs.validate-test.result == 'success'", apply)
        self.assertIn("needs.plan-test-cleanup.result == 'success'", apply)
        self.assertIn('auto_destroy:\n', workflow)
        self.assertIn('terraform-lifecycle-test-', workflow)
        for job in (plan, apply):
            for guard in ("github.event_name == 'workflow_dispatch'", "github.ref == 'refs/heads/main'", "inputs.environment == 'test' && inputs.apply && inputs.auto_destroy", "vars.TERRAFORM_TEST_DESTROY_ENABLED == 'true'", "vars.TERRAFORM_TEST_S3_PLAN_HANDOFF_ENABLED == 'true'"):
                self.assertIn(guard, job)
        self.assertIn('environment: test-plan\n', plan)
        self.assertIn('TARGET_MODE: test-destroy', plan)
        self.assertIn('/cleanup/tfplan', plan)
        self.assertIn('/cleanup/diagnostics/plan.log', plan)
        self.assertIn('authorize_test_cleanup.py --plan environments/test/tfplan --scope-only', plan)
        self.assertIn('environment: test\n', apply)
        self.assertIn('PLAN_PURPOSE: cleanup', apply)
        self.assertIn('TEST_DIAGNOSTIC_PHASE: cleanup', apply)
        self.assertNotIn('needs.plan-test.outputs.', apply)
        self.assertNotIn('TERRAFORM_DESTRUCTION_APPROVAL', apply)
        self.assertNotIn('--require-approval', apply)
        self.assertLess(apply.index('verify_plan_handoff.sh'), apply.index('authorize_test_cleanup.py'))
        self.assertLess(apply.index('authorize_test_cleanup.py'), apply.index('sha256sum --check'))
        self.assertLess(apply.index('sha256sum --check'), apply.index('terraform -chdir=environments/test apply'))
        self.assertLess(apply.index('terraform -chdir=environments/test apply'), apply.index('state list'))
        handoff = (root / 'scripts/gha/verify_plan_handoff.sh').read_text(encoding='utf-8')
        self.assertIn('cleanup) test "$TARGET_ENV" = test; plan_suffix=cleanup/tfplan', handoff)
        diagnostics = (root / 'scripts/gha/test_diagnostics.sh').read_text(encoding='utf-8')
        self.assertIn('cleanup) prefix="$prefix/cleanup"', diagnostics)
