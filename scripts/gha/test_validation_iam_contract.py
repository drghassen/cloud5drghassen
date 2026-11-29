import ast
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT / 'bootstrap/github-terraform-test-validation/policy.json'
SCRIPT = ROOT / 'scripts/gha/validate_test_deployment.py'
PREFIX = {'elbv2': 'elasticloadbalancing', 's3api': 's3'}
S3_EXCEPTIONS = {'get-public-access-block': 'GetBucketPublicAccessBlock',
                 'get-bucket-encryption': 'GetEncryptionConfiguration',
                 'get-bucket-lifecycle-configuration': 'GetLifecycleConfiguration'}
SPECIAL = {('rds','describe-db-instances'): 'DescribeDBInstances',
           ('ec2','describe-vpcs'): 'DescribeVpcs'}

def action(service, operation):
    if service == 's3api' and operation in S3_EXCEPTIONS:
        name = S3_EXCEPTIONS[operation]
    else:
        name = SPECIAL.get((service, operation), ''.join(x.title() for x in operation.split('-')))
    return PREFIX.get(service, service) + ':' + name

class ValidationPolicyContract(unittest.TestCase):
    def test_exact_cli_read_action_set(self):
        expected = set()
        for node in ast.walk(ast.parse(SCRIPT.read_text(encoding='utf-8'))):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                continue
            if node.func.id == 'aws' and len(node.args) >= 2 and all(isinstance(x, ast.Constant) and isinstance(x.value, str) for x in node.args[:2]):
                expected.add(action(node.args[0].value, node.args[1].value))
            if node.func.id == 's3' and node.args and isinstance(node.args[0], ast.Constant):
                expected.add(action('s3api', node.args[0].value))
        expected.discard('sts:GetCallerIdentity')
        statements = json.loads(POLICY.read_text(encoding='utf-8'))['Statement']
        actual = {a for s in statements for a in s['Action']}
        self.assertEqual(actual, expected)
        self.assertEqual(len(actual), 30)

    def test_regional_scope_and_no_wildcard_actions(self):
        statements = json.loads(POLICY.read_text(encoding='utf-8'))['Statement']
        for s in statements:
            self.assertEqual(s['Effect'], 'Allow')
            self.assertEqual(s['Condition']['StringEquals']['aws:RequestedRegion'], 'eu-west-1')
            for a in s['Action']:
                self.assertRegex(a, r'^[a-z0-9]+:(Describe|Get|List)[A-Za-z]+$')
            if s['Resource'] == '*':
                self.assertTrue(all(a.startswith(('ec2:Describe', 'elasticloadbalancing:Describe', 'autoscaling:Describe')) or a == 'cloudwatch:GetMetricStatistics' for a in s['Action']))
            else:
                for resource in [s['Resource']] if isinstance(s['Resource'], str) else s['Resource']:
                    self.assertIn('cloud5-infra-test-', resource)
                    self.assertNotIn('*', resource)
                    self.assertNotIn('terraform-drghassen-state', resource)

if __name__ == '__main__': unittest.main()
