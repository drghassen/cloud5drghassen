"""Synthetic complete greenfield gate regression; no private plan data."""
import copy
import json
import unittest

from check_plan_ownership import validate_plan
import test_greenfield_network as network
from test_greenfield_network import item, TAGS, COMMIT, DIGEST
from test_greenfield_storage import BUCKET, POLICY, resource

TRUST = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "ec2.amazonaws.com"}, "Action": "sts:AssumeRole"}]}


def full_greenfield_fixture():
    plan = network.NetworkOwnershipTest().test_audited_unknown_greenfield_links(build_only=True)
    changes = plan["resource_changes"]
    changes += [resource("aws_s3_bucket", {"bucket": BUCKET, "force_destroy": False, "tags_all": dict(TAGS)})]
    configs = {
        "aws_s3_bucket_public_access_block": {k: True for k in ("block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets")},
        "aws_s3_bucket_ownership_controls": {"rule": [{"object_ownership": "BucketOwnerEnforced"}]},
        "aws_s3_bucket_versioning": {"versioning_configuration": [{"status": "Enabled"}]},
        "aws_s3_bucket_server_side_encryption_configuration": {"rule": [{"apply_server_side_encryption_by_default": [{"sse_algorithm": "AES256"}]}]},
        "aws_s3_bucket_lifecycle_configuration": {"rule": [{"id": "expire-old-versions-and-incomplete-uploads", "status": "Enabled", "noncurrent_version_expiration": [{"noncurrent_days": 90}], "abort_incomplete_multipart_upload": [{"days_after_initiation": 7}]}]},
        "aws_s3_bucket_policy": {"policy": json.dumps(POLICY)},
    }
    for kind, values in configs.items():
        changes.append(resource(kind, {"bucket": BUCKET, **values}))
    changes.append(item("module.security.aws_iam_role.web_instance", "aws_iam_role", {"name": "cloud5-infra-test-web-instance-role", "assume_role_policy": json.dumps(TRUST), "tags_all": dict(TAGS)}))
    changes.append(item("module.security.aws_iam_role_policy_attachment.systems_manager", "aws_iam_role_policy_attachment", {"role": "cloud5-infra-test-web-instance-role", "policy_arn": "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"}))
    remaining = [
        ("module.network.aws_default_security_group.this", "aws_default_security_group"),
        ("module.network.aws_eip.nat[0]", "aws_eip"),
        ("module.security.aws_security_group.alb", "aws_security_group"),
        ("module.security.aws_security_group.web", "aws_security_group"),
        ("module.security.aws_vpc_security_group_ingress_rule.alb_http", "aws_vpc_security_group_ingress_rule"),
        ("module.security.aws_vpc_security_group_ingress_rule.web_from_alb", "aws_vpc_security_group_ingress_rule"),
        ("module.security.aws_vpc_security_group_egress_rule.alb_to_web", "aws_vpc_security_group_egress_rule"),
        ("module.security.aws_vpc_security_group_egress_rule.web_https", "aws_vpc_security_group_egress_rule"),
        ("module.load_balancer.aws_lb.this", "aws_lb"),
        ("module.load_balancer.aws_lb_target_group.web", "aws_lb_target_group"),
        ("module.load_balancer.aws_lb_listener.http", "aws_lb_listener"),
        ("module.compute.aws_launch_template.web", "aws_launch_template"),
        ("module.database.aws_db_subnet_group.this", "aws_db_subnet_group"),
        ("module.database.aws_security_group.database", "aws_security_group"),
        ("module.database.aws_vpc_security_group_ingress_rule.from_web", "aws_vpc_security_group_ingress_rule"),
        ("module.database.aws_db_instance.this", "aws_db_instance"),
        ("aws_vpc_security_group_egress_rule.web_to_database", "aws_vpc_security_group_egress_rule"),
    ]
    changes.extend(item(address, kind, {"tags_all": dict(TAGS)}) for address, kind in remaining)
    changes.append(item("module.security.aws_iam_instance_profile.web_instance", "aws_iam_instance_profile", {"name": "cloud5-infra-test-web-instance-profile", "role": "cloud5-infra-test-web-instance-role", "tags_all": dict(TAGS)}))
    changes.append(item("module.compute.aws_autoscaling_group.web", "aws_autoscaling_group", {"name": "cloud5-infra-test-web-asg", "tag": [{"key": k, "value": v} for k, v in TAGS.items()]}))
    changes.append(item("module.compute.aws_autoscaling_policy.cpu_target", "aws_autoscaling_policy", {"autoscaling_group_name": "cloud5-infra-test-web-asg"}))
    from test_test_observability_ownership import test_alarm, test_topic, TEST
    from test_monitoring_ownership import dashboard
    changes.append(test_topic())
    changes.extend(test_alarm(name) for name in TEST["alarms"])
    board = dashboard()
    board["change"]["after"]["dashboard_name"] = TEST["dashboard"]
    changes.append(board)
    return plan


class IntegratedGreenfieldTest(unittest.TestCase):
    def test_full_synthetic_creation_remains_fail_closed(self):
        plan = full_greenfield_fixture()
        self.assertEqual(len(plan["resource_changes"]), 57)
        self.assertEqual(len({r["address"] for r in plan["resource_changes"]}), 57)
        validate_plan(plan, "test", COMMIT, DIGEST)
        for kind, field in (("aws_s3_bucket_policy", "policy"), ("aws_s3_bucket_versioning", "versioning_configuration"), ("aws_s3_bucket_lifecycle_configuration", "rule")):
            bad = copy.deepcopy(plan)
            target = next(r for r in bad["resource_changes"] if r["type"] == kind)
            target["change"]["after_unknown"][field] = True
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                validate_plan(bad, "test", COMMIT, DIGEST)

    def test_rejects_foreign_role_trust_and_profile_relation(self):
        for address, field, value in (
            ("module.security.aws_iam_role.web_instance", "assume_role_policy", json.dumps({**TRUST, "Statement": [{**TRUST["Statement"][0], "Principal": {"Service": "lambda.amazonaws.com"}}]})),
            ("module.security.aws_iam_instance_profile.web_instance", "role", "cloud5-infra-prod-web-instance-role"),
        ):
            bad = full_greenfield_fixture()
            target = next(r for r in bad["resource_changes"] if r["address"] == address)
            target["change"]["after"][field] = value
            with self.subTest(address=address, field=field), self.assertRaises(ValueError):
                validate_plan(bad, "test", COMMIT, DIGEST)
