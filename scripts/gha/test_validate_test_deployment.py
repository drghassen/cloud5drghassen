import contextlib
import io
import unittest
from unittest.mock import Mock, patch
import validate_test_deployment as v

class ValidationTests(unittest.TestCase):
    def test_matching_tags(self):
        v.owned([{'Key':k,'Value':x} for k,x in v.TAGS.items()], 'resource')

    def test_foreign_environment(self):
        tags = dict(v.TAGS, Environment='prod')
        with self.assertRaises(v.CheckError):
            v.owned([{'Key':k,'Value':x} for k,x in tags.items()], 'resource')

    def test_private_ingress(self):
        v.exact_ingress({'IpPermissions':[{'IpProtocol':'tcp','FromPort':5432,'ToPort':5432,'UserIdGroupPairs':[{'GroupId':'sg-web'}]}]}, 'sg-web',5432)

    def test_public_ingress_denied(self):
        with self.assertRaises(v.CheckError):
            v.exact_ingress({'IpPermissions':[{'IpProtocol':'tcp','FromPort':5432,'ToPort':5432,'UserIdGroupPairs':[{'GroupId':'sg-web'}],'IpRanges':[{'CidrIp':'0.0.0.0/0'}]}]}, 'sg-web',5432)

    def test_missing_resource(self):
        with self.assertRaises(v.CheckError): v.one([], 'resource')

    def test_wrong_account_stops_all_checks(self):
        validator = Mock()
        validator.identity.side_effect = v.CheckError('wrong account')
        self.assertEqual(v.run(validator,0)[0]['status'],'FAIL')
        validator.checks.assert_not_called()

    def test_failed_check_stays_failed(self):
        validator = Mock()
        bad = Mock(side_effect=v.CheckError('not ready'))
        validator.checks.return_value = [('T01','pass',Mock()),('T02','fail',bad)]
        self.assertEqual([r['status'] for r in v.run(validator,0)], ['PASS','FAIL'])

    def test_each_check_logs_attempt_retry_and_final_without_detail(self):
        validator = Mock()
        check = Mock(side_effect=[v.CheckError('PRIVATE DETAIL'), None])
        validator.checks.return_value = [('T01', 'HTTP smoke test', check)]
        output = io.StringIO()
        with patch('validate_test_deployment.time.monotonic', side_effect=[0, 0, 0, 0]), \
             patch('validate_test_deployment.time.sleep'), contextlib.redirect_stdout(output):
            results = v.run(validator, 30)
        text = output.getvalue()
        self.assertEqual(results[0]['status'], 'PASS')
        self.assertIn('[INFO] T01 HTTP smoke test — attempt 1', text)
        self.assertIn('[WARN] T01 HTTP smoke test — attempt 1 failed; retry pending', text)
        self.assertIn('[PASS] T01 HTTP smoke test — attempt 2', text)
        self.assertIn('[PASS] T01 HTTP smoke test — final', text)
        self.assertNotIn('PRIVATE DETAIL', text)

    def test_runtime_final_counts(self):
        cases = [
            ([{'id': f'T{i:02d}', 'status': 'PASS'} for i in range(1, 13)],
             '12/12 passed, 0 failed, 0 not executed'),
            ([{'id': 'T01', 'status': 'PASS'}, {'id': 'T02', 'status': 'FAIL'}],
             '1/12 passed, 1 failed, 10 not executed'),
            ([{'id': 'PRE', 'status': 'FAIL'}],
             '0/12 passed, 0 failed, 12 not executed'),
        ]
        for results, expected in cases:
            with self.subTest(results=results), contextlib.redirect_stdout(io.StringIO()) as output:
                v.report_runtime_counts(results)
                self.assertIn(expected, output.getvalue())

    @patch('validate_test_deployment.aws')
    def test_identity(self, aws):
        aws.return_value = {'Account':v.ACCOUNT, 'Arn':v.VALIDATION_ARN}
        v.Validator(1).identity()
        aws.return_value = {'Account':'000000000000'}
        with self.assertRaises(v.CheckError): v.Validator(1).identity()

    @patch('validate_test_deployment.s3')
    def test_lifecycle_restrictive_filter_denied(self, s3):
        s3.side_effect = [{'Status':'Enabled'},{'Rules':[{'ID':'expire-old-versions-and-incomplete-uploads','Status':'Enabled','Filter':{'Prefix':'archive/'},'NoncurrentVersionExpiration':{'NoncurrentDays':90},'AbortIncompleteMultipartUpload':{'DaysAfterInitiation':7}}]}]
        with self.assertRaises(v.CheckError): v.Validator(1).lifecycle()

    @patch('validate_test_deployment.s3')
    def test_lifecycle_unfiltered_accepted(self, s3):
        s3.side_effect = [{'Status':'Enabled'},{'Rules':[{'ID':'expire-old-versions-and-incomplete-uploads','Status':'Enabled','Filter':{'Prefix':''},'NoncurrentVersionExpiration':{'NoncurrentDays':90},'AbortIncompleteMultipartUpload':{'DaysAfterInitiation':7}}]}]
        v.Validator(1).lifecycle()

    @patch('validate_test_deployment.subprocess.run')
    def test_cli_failure_does_not_leak_diagnostic(self, run):
        run.return_value = Mock(returncode=1,stderr='PRIVATE',stdout='')
        with self.assertRaises(v.CheckError) as exc: v.aws('ec2','describe-vpcs')
        self.assertNotIn('PRIVATE',str(exc.exception))

    def test_invalid_dns_rejected(self):
        with self.assertRaises(v.CheckError): v.http_check('example.com')

    @patch('validate_test_deployment.aws')
    def test_same_account_apply_role_rejected(self, aws):
        aws.return_value = {'Account': v.ACCOUNT, 'Arn': v.VALIDATION_ARN.replace('validation', 'apply')}
        with self.assertRaises(v.CheckError):
            v.Validator(1).identity()

    @patch('validate_test_deployment.aws')
    def test_same_account_iam_user_rejected(self, aws):
        aws.return_value = {'Account': v.ACCOUNT, 'Arn': f'arn:aws:iam::{v.ACCOUNT}:user/operator'}
        with self.assertRaises(v.CheckError):
            v.Validator(1).identity()

    @patch('validate_test_deployment.aws')
    def test_wrong_session_rejected(self, aws):
        aws.return_value = {'Account': v.ACCOUNT, 'Arn': v.VALIDATION_ARN + '-other'}
        with self.assertRaises(v.CheckError):
            v.Validator(1).identity()

    @patch('validate_test_deployment.urllib.request.build_opener')
    def test_dns_userinfo_rejected_before_request(self, opener):
        with self.assertRaises(v.CheckError):
            v.http_check('other@cloud5-infra-test-alb-123.eu-west-1.elb.amazonaws.com')
        opener.assert_not_called()

    def test_expected_egress_accepted(self):
        v.exact_tcp_rules([
            {'IpProtocol':'tcp','FromPort':443,'ToPort':443,'IpRanges':[{'CidrIp':'0.0.0.0/0'}]},
            {'IpProtocol':'tcp','FromPort':5432,'ToPort':5432,'UserIdGroupPairs':[{'GroupId':'sg-db'}]},
        ], [('cidr','0.0.0.0/0',443),('sg','sg-db',5432)])

    def test_egress_extra_peer_rejected(self):
        with self.assertRaises(v.CheckError):
            v.exact_tcp_rules([{'IpProtocol':'tcp','FromPort':443,'ToPort':443,
                               'IpRanges':[{'CidrIp':'0.0.0.0/0'}],
                               'Ipv6Ranges':[{'CidrIpv6':'::/0'}]}], [('cidr','0.0.0.0/0',443)])

    def test_all_protocol_egress_rejected(self):
        with self.assertRaises(v.CheckError):
            v.exact_tcp_rules([{'IpProtocol':'-1','IpRanges':[{'CidrIp':'0.0.0.0/0'}]}], [])

if __name__ == '__main__': unittest.main()
