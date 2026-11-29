import copy
import json
import unittest

from check_plan_ownership import validate_plan

COMMIT = "a" * 40
DIGEST = "b" * 64
BUCKET = "cloud5-infra-test-storage-326553917564"
TAGS = {"Owner": "drghassen", "Project": "terraform-cloud-project", "Environment": "test", "ManagedBy": "Terraform"}
POLICY = {"Version": "2012-10-17", "Statement": [{"Sid": "DenyInsecureTransport", "Effect": "Deny", "Principal": "*", "Action": "s3:*", "Resource": [f"arn:aws:s3:::{BUCKET}", f"arn:aws:s3:::{BUCKET}/*"], "Condition": {"Bool": {"aws:SecureTransport": "false"}}}]}


def resource(kind, after):
    return {"mode": "managed", "address": f"module.storage.{kind}.this", "type": kind, "change": {"actions": ["create"], "before": None, "after": after, "after_unknown": {}}}


def fixture(kind, values):
    parent = resource("aws_s3_bucket", {"bucket": BUCKET, "force_destroy": False, "tags_all": dict(TAGS)})
    return {"resource_changes": [parent, resource(kind, {"bucket": BUCKET, **values})]}


class StorageOwnershipTest(unittest.TestCase):
    def check(self, plan, approval=None):
        validate_plan(plan, "test", COMMIT, DIGEST, approval)

    def test_owned_children(self):
        configs = {
            "aws_s3_bucket_public_access_block": {k: True for k in ("block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets")},
            "aws_s3_bucket_ownership_controls": {"rule": [{"object_ownership": "BucketOwnerEnforced"}]},
            "aws_s3_bucket_versioning": {"versioning_configuration": [{"status": "Enabled"}]},
            "aws_s3_bucket_server_side_encryption_configuration": {"rule": [{"apply_server_side_encryption_by_default": [{"sse_algorithm": "AES256"}]}]},
            "aws_s3_bucket_lifecycle_configuration": {"rule": [{"id": "expire-old-versions-and-incomplete-uploads", "status": "Enabled", "noncurrent_version_expiration": [{"noncurrent_days": 90}], "abort_incomplete_multipart_upload": [{"days_after_initiation": 7}]}]},
            "aws_s3_bucket_policy": {"policy": json.dumps(POLICY)},
        }
        for kind, values in configs.items():
            with self.subTest(kind=kind): self.check(fixture(kind, values))

    def test_lifecycle_accepts_provider_empty_filter_shape(self):
        plan = fixture("aws_s3_bucket_lifecycle_configuration", {"rule": [{
            "id": "expire-old-versions-and-incomplete-uploads",
            "status": "Enabled",
            "filter": [{
                "and": [],
                "object_size_greater_than": None,
                "object_size_less_than": None,
                "prefix": "",
                "tag": [],
            }],
            "expiration": [],
            "noncurrent_version_expiration": [{"newer_noncurrent_versions": None, "noncurrent_days": 90}],
            "noncurrent_version_transition": [],
            "prefix": "",
            "transition": [],
            "abort_incomplete_multipart_upload": [{"days_after_initiation": 7}],
        }], "timeouts": None, "transition_default_minimum_object_size": "all_storage_classes_128K"})
        plan["resource_changes"][1]["change"]["after_unknown"] = {
            "expected_bucket_owner": True,
            "id": True,
            "rule": [{
                "abort_incomplete_multipart_upload": [{}],
                "expiration": [],
                "filter": [{"and": [], "tag": []}],
                "noncurrent_version_expiration": [{}],
                "noncurrent_version_transition": [],
                "transition": [],
            }],
        }
        self.check(plan)

        restrictive = copy.deepcopy(plan)
        restrictive["resource_changes"][1]["change"]["after"]["rule"][0]["filter"][0]["prefix"] = "archive/"
        with self.assertRaises(ValueError): self.check(restrictive)

    def test_reject_unsafe_or_unproven_policy_and_parent(self):
        for case in ("missing", "foreign", "foreign-owner", "force-destroy", "unknown-bucket", "unknown-policy", "permissive", "wrong-bucket"):
            plan = fixture("aws_s3_bucket_policy", {"policy": json.dumps(POLICY)})
            parent, child = plan["resource_changes"]
            if case == "missing": plan["resource_changes"] = [child]
            elif case == "foreign": parent["change"]["after"]["bucket"] = "foreign"
            elif case == "foreign-owner": parent["change"]["after"]["tags_all"]["Owner"] = "foreign"
            elif case == "force-destroy": parent["change"]["after"]["force_destroy"] = True
            elif case == "unknown-bucket": child["change"]["after_unknown"]["bucket"] = True
            elif case == "unknown-policy": child["change"]["after_unknown"]["policy"] = True
            elif case == "permissive": child["change"]["after"]["policy"] = json.dumps({"Statement": [{"Effect": "Allow", "Principal": "*", "Action": "s3:*", "Resource": "*"}]})
            else:
                policy = copy.deepcopy(POLICY)
                policy["Statement"][0]["Resource"] = ["arn:aws:s3:::other", "arn:aws:s3:::other/*"]
                child["change"]["after"]["policy"] = json.dumps(policy)
            with self.subTest(case=case), self.assertRaises(ValueError): self.check(plan)

    def test_child_deletion_needs_plan_specific_approval(self):
        plan = fixture("aws_s3_bucket_policy", {"policy": json.dumps(POLICY)})
        for r in plan["resource_changes"]:
            r["change"].update(actions=["delete"], before=copy.deepcopy(r["change"]["after"]), after=None)
        addresses = [r["address"] for r in plan["resource_changes"]]
        for approval in (None, {"environment": "test", "commit": "c" * 40, "sha256": DIGEST, "addresses": addresses}, {"environment": "test", "commit": COMMIT, "sha256": "d" * 64, "addresses": addresses}):
            with self.assertRaises(ValueError): self.check(plan, approval)
        self.check(plan, {"environment": "test", "commit": COMMIT, "sha256": DIGEST, "addresses": addresses})

    def test_versioning_only_provider_computed_mfa_may_be_unknown(self):
        plan = fixture("aws_s3_bucket_versioning", {"versioning_configuration": [{"status": "Enabled"}]})
        plan["resource_changes"][1]["change"]["after_unknown"]["versioning_configuration"] = [{"mfa_delete": True}]
        self.check(plan)
        plan["resource_changes"][1]["change"]["after_unknown"]["versioning_configuration"] = [{"status": True, "mfa_delete": True}]
        with self.assertRaises(ValueError): self.check(plan)
