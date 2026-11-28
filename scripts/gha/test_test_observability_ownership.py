import copy
import json
import unittest

from check_plan_ownership import SNS_ADDRESS, validate_plan
from test_monitoring_ownership import dashboard
from test_notifications_ownership import alarm, topic

COMMIT = "a" * 40
DIGEST = "b" * 64
TEST = {
    "topic_name": "cloud5-infra-test-alerts",
    "topic_arn": "arn:aws:sns:eu-west-1:326553917564:cloud5-infra-test-alerts",
    "kms_arn": "arn:aws:kms:eu-west-1:326553917564:key/8f053e2f-9f84-4d50-8bf9-59d9cd147a83",
    "dashboard": "cloud5-infra-test-operations",
    "alarms": {
        "healthy-hosts-low": "cloud5-infra-test-healthy-hosts-low",
        "alb-5xx-high": "cloud5-infra-test-alb-5xx-high",
        "ec2-cpu-high": "cloud5-infra-test-ec2-cpu-high",
        "rds-storage-low": "cloud5-infra-test-rds-storage-low",
    },
}
DEV_TOPIC = "arn:aws:sns:eu-west-1:326553917564:cloud5-infra-dev-alerts"
DEV_KMS = "arn:aws:kms:eu-west-1:326553917564:key/e3457e7c-9593-498b-af07-d697ae114a45"
TEST_POLICY = {
    "Version": "2012-10-17",
    "Statement": [
        {"Sid": "AllowAccountTopicManagement", "Effect": "Allow", "Principal": {"AWS": "arn:aws:iam::326553917564:root"},
         "Action": ["sns:GetTopicAttributes", "sns:SetTopicAttributes", "sns:DeleteTopic", "sns:Subscribe", "sns:ListSubscriptionsByTopic"], "Resource": TEST["topic_arn"]},
        {"Sid": "AllowProjectCloudWatchAlarms", "Effect": "Allow", "Principal": {"Service": "cloudwatch.amazonaws.com"},
         "Action": "sns:Publish", "Resource": TEST["topic_arn"], "Condition": {
             "StringEquals": {"aws:SourceAccount": "326553917564"},
             "ArnEquals": {"aws:SourceArn": [
                 "arn:aws:cloudwatch:eu-west-1:326553917564:alarm:cloud5-infra-test-alb-5xx-high",
                 "arn:aws:cloudwatch:eu-west-1:326553917564:alarm:cloud5-infra-test-ec2-cpu-high",
                 "arn:aws:cloudwatch:eu-west-1:326553917564:alarm:cloud5-infra-test-healthy-hosts-low",
                 "arn:aws:cloudwatch:eu-west-1:326553917564:alarm:cloud5-infra-test-rds-storage-low",
             ]},
         }},
    ],
}


def test_topic():
    resource = topic()
    resource["change"]["after"].update(name=TEST["topic_name"], kms_master_key_id=TEST["kms_arn"], policy=json.dumps(TEST_POLICY))
    resource["change"]["after"]["tags_all"]["Environment"] = "test"
    return resource


def test_alarm(name):
    resource = alarm()
    resource["address"] = f'module.monitoring.aws_cloudwatch_metric_alarm.this["{name}"]'
    resource["change"]["after"].update(alarm_name=TEST["alarms"][name], alarm_actions=[TEST["topic_arn"]], ok_actions=[TEST["topic_arn"]])
    resource["change"]["after"]["tags_all"]["Environment"] = "test"
    return resource


class TestObservabilityOwnership(unittest.TestCase):
    def check(self, resource, env="test", approval=None):
        validate_plan({"resource_changes": [resource]}, env, COMMIT, DIGEST, approval)

    def test_valid_dashboard_alarms_and_topic(self):
        board = dashboard()
        board["change"]["after"]["dashboard_name"] = TEST["dashboard"]
        self.check(board)
        self.check(test_topic())
        for name in TEST["alarms"]:
            with self.subTest(name=name):
                self.check(test_alarm(name))

    def test_updates_and_destruction_require_matching_approval(self):
        resource = test_topic()
        before = copy.deepcopy(resource["change"]["after"])
        before["arn"] = TEST["topic_arn"]
        resource["change"].update(actions=["update"], before=before)
        self.check(resource)
        resource["change"].update(actions=["delete"], after=None)
        for approval in (None, {"environment": "dev", "commit": COMMIT, "sha256": DIGEST, "addresses": [SNS_ADDRESS]}):
            with self.assertRaises(ValueError):
                self.check(resource, approval=approval)
        self.check(resource, approval={"environment": "test", "commit": COMMIT, "sha256": DIGEST, "addresses": [SNS_ADDRESS]})

    def test_cross_environment_and_prod_denied(self):
        for resource, env in ((topic(), "test"), (test_topic(), "dev"), (test_topic(), "prod"), (test_alarm("healthy-hosts-low"), "prod"), (dashboard(), "test"), (dashboard(), "prod")):
            with self.subTest(env=env, address=resource["address"]), self.assertRaises(ValueError):
                self.check(resource, env)
        for env, other in (("test", "dev"), ("dev", "test")):
            resource = test_topic() if env == "test" else topic()
            resource["change"]["after"]["kms_master_key_id"] = DEV_KMS if other == "dev" else TEST["kms_arn"]
            with self.subTest(env=env), self.assertRaises(ValueError):
                self.check(resource, env)
        resource = test_alarm("healthy-hosts-low")
        resource["change"]["after"]["alarm_name"] = "cloud5-infra-dev-healthy-hosts-low"
        with self.assertRaises(ValueError):
            self.check(resource)
        resource = test_alarm("healthy-hosts-low")
        resource["change"]["after"]["alarm_actions"] = [DEV_TOPIC]
        with self.assertRaises(ValueError):
            self.check(resource)

    def test_invalid_policy_tags_and_unknowns(self):
        for mutation in ("permissive", "foreign", "missing_tags", "foreign_tags", "unknown"):
            resource = test_topic()
            after = resource["change"]["after"]
            if mutation == "permissive":
                policy = copy.deepcopy(TEST_POLICY)
                policy["Statement"].append({"Effect": "Allow", "Principal": "*", "Action": "sns:Publish", "Resource": "*"})
                after["policy"] = json.dumps(policy)
            elif mutation == "foreign":
                policy = copy.deepcopy(TEST_POLICY)
                policy["Statement"][1]["Condition"]["ArnEquals"]["aws:SourceArn"].append("arn:aws:cloudwatch:eu-west-1:111122223333:alarm:foreign")
                after["policy"] = json.dumps(policy)
            elif mutation == "missing_tags":
                del after["tags_all"]
            elif mutation == "foreign_tags":
                after["tags_all"]["Owner"] = "foreign"
            else:
                resource["change"]["after_unknown"]["kms_master_key_id"] = True
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                self.check(resource)

    def test_security_fields_unknown_or_foreign(self):
        for field in ("kms_master_key_id", "policy", "tags_all"):
            resource = test_topic()
            resource["change"]["after_unknown"][field] = True
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.check(resource)
        resource = test_alarm("healthy-hosts-low")
        resource["change"]["after_unknown"]["alarm_actions"] = [True]
        with self.assertRaises(ValueError):
            self.check(resource)
        resource = test_alarm("healthy-hosts-low")
        resource["change"]["after"]["ok_actions"] = [DEV_TOPIC]
        with self.assertRaises(ValueError):
            self.check(resource)

    def test_alarm_and_dashboard_destruction_requires_exact_approval(self):
        board = dashboard()
        board["change"]["after"]["dashboard_name"] = TEST["dashboard"]
        for resource in (test_alarm("healthy-hosts-low"), board):
            resource["change"].update(actions=["delete"], before=copy.deepcopy(resource["change"]["after"]), after=None)
            address = resource["address"]
            for commit, digest in ((COMMIT, DIGEST), ("c" * 40, DIGEST), (COMMIT, "d" * 64)):
                approval = None if commit == COMMIT and digest == DIGEST else {"environment": "test", "commit": commit, "sha256": digest, "addresses": [address]}
                with self.subTest(address=address, approval=approval), self.assertRaises(ValueError):
                    self.check(resource, approval=approval)
            self.check(resource, approval={"environment": "test", "commit": COMMIT, "sha256": DIGEST, "addresses": [address]})


if __name__ == "__main__":
    unittest.main()
