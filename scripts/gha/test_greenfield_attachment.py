import copy
import unittest

from check_plan_ownership import validate_plan

COMMIT = "a" * 40
DIGEST = "b" * 64
ROLE = "module.security.aws_iam_role.web_instance"
ATTACHMENT = "module.security.aws_iam_role_policy_attachment.systems_manager"
POLICY = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
TAGS = {"Owner": "drghassen", "Project": "terraform-cloud-project", "Environment": "test", "ManagedBy": "Terraform"}


def fixture():
    parent = {"mode": "managed", "type": "aws_iam_role", "address": ROLE, "change": {"actions": ["create"], "before": None, "after": {"name": "cloud5-infra-test-web-instance-role", "tags_all": dict(TAGS)}, "after_unknown": {}}}
    child = {"mode": "managed", "type": "aws_iam_role_policy_attachment", "address": ATTACHMENT, "change": {"actions": ["create"], "before": None, "after": {"role": "cloud5-infra-test-web-instance-role", "policy_arn": POLICY}, "after_unknown": {}}}
    return {"resource_changes": [parent, child]}


class AttachmentOwnershipTest(unittest.TestCase):
    def check(self, plan, approval=None):
        validate_plan(plan, "test", COMMIT, DIGEST, approval)

    def test_owned_role_and_policy(self):
        self.check(fixture())

    def test_reject_missing_foreign_or_unknown(self):
        for case in ("missing", "foreign-role", "foreign-owner", "wrong-policy", "unknown", "indexed", "wrong-type"):
            plan = fixture()
            parent, child = plan["resource_changes"]
            if case == "missing": plan["resource_changes"] = [child]
            elif case == "foreign-role": child["change"]["after"]["role"] = "cloud5-infra-dev-web-instance-role"
            elif case == "foreign-owner": parent["change"]["after"]["tags_all"]["Owner"] = "other"
            elif case == "wrong-policy": child["change"]["after"]["policy_arn"] = "arn:aws:iam::aws:policy/AdministratorAccess"
            elif case == "unknown": child["change"]["after_unknown"]["policy_arn"] = True
            elif case == "indexed": child["address"] += "[0]"
            else: child["type"] = "aws_iam_role"
            with self.subTest(case=case), self.assertRaises(ValueError): self.check(plan)

    def test_deletion_requires_exact_approval(self):
        plan = fixture()
        for resource in plan["resource_changes"]:
            resource["change"].update(actions=["delete"], before=copy.deepcopy(resource["change"]["after"]), after=None)
        approval = {"environment": "test", "commit": COMMIT, "sha256": DIGEST, "addresses": [ROLE, ATTACHMENT]}
        for bad in (None, {**approval, "commit": "c" * 40}, {**approval, "sha256": "d" * 64}, {**approval, "addresses": [ROLE]}):
            with self.subTest(approval=bad), self.assertRaises(ValueError): self.check(plan, bad)
        self.check(plan, approval)
