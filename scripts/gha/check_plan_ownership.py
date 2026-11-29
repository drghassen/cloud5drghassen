#!/usr/bin/env python3
"""Conservative ownership gate for the exact saved Terraform plan.

Only the known Auto Scaling policy child is accepted after its parent group is
verified in the same plan. No plan JSON or tag values are logged.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ALLOWED = {
    "module.notifications.aws_sns_topic.alerts": "aws_sns_topic",
    "module.monitoring.aws_cloudwatch_metric_alarm.this": "aws_cloudwatch_metric_alarm",
    "module.network.aws_vpc.this": "aws_vpc",
    "module.network.aws_default_security_group.this": "aws_default_security_group",
    "module.network.aws_subnet.public": "aws_subnet",
    "module.network.aws_subnet.private_app": "aws_subnet",
    "module.network.aws_subnet.private_db": "aws_subnet",
    "module.network.aws_internet_gateway.this": "aws_internet_gateway",
    "module.network.aws_route_table.public": "aws_route_table",
    "module.network.aws_route_table.private_app": "aws_route_table",
    "module.network.aws_route_table.private_db": "aws_route_table",
    "module.network.aws_eip.nat": "aws_eip",
    "module.network.aws_nat_gateway.this": "aws_nat_gateway",
    "module.security.aws_security_group.alb": "aws_security_group",
    "module.security.aws_security_group.web": "aws_security_group",
    "module.security.aws_vpc_security_group_ingress_rule.alb_http": "aws_vpc_security_group_ingress_rule",
    "module.security.aws_vpc_security_group_ingress_rule.alb_https": "aws_vpc_security_group_ingress_rule",
    "module.security.aws_vpc_security_group_ingress_rule.web_from_alb": "aws_vpc_security_group_ingress_rule",
    "module.security.aws_vpc_security_group_egress_rule.alb_to_web": "aws_vpc_security_group_egress_rule",
    "module.security.aws_vpc_security_group_egress_rule.web_https": "aws_vpc_security_group_egress_rule",
    "module.security.aws_iam_role.web_instance": "aws_iam_role",
    "module.security.aws_iam_instance_profile.web_instance": "aws_iam_instance_profile",
    "module.load_balancer.aws_lb.this": "aws_lb",
    "module.load_balancer.aws_lb_target_group.web": "aws_lb_target_group",
    "module.load_balancer.aws_lb_listener.http": "aws_lb_listener",
    "module.load_balancer.aws_lb_listener.https": "aws_lb_listener",
    "module.compute.aws_launch_template.web": "aws_launch_template",
    "module.compute.aws_autoscaling_group.web": "aws_autoscaling_group",
    "module.database.aws_db_subnet_group.this": "aws_db_subnet_group",
    "module.database.aws_security_group.database": "aws_security_group",
    "module.database.aws_vpc_security_group_ingress_rule.from_web": "aws_vpc_security_group_ingress_rule",
    "module.database.aws_db_instance.this": "aws_db_instance",
    "module.storage.aws_s3_bucket.this": "aws_s3_bucket",
    "aws_vpc_security_group_egress_rule.web_to_database": "aws_vpc_security_group_egress_rule",
}
INDEX = re.compile(r'\[(?:\d+|"[^"\[\]]+")\]$')


def unknown(value):
    if isinstance(value, dict):
        return any(unknown(v) for v in value.values())
    if isinstance(value, list):
        return any(unknown(v) for v in value)
    return value is True


def tags(value, resource_type):
    if not isinstance(value, dict):
        return None
    if resource_type == "aws_autoscaling_group":
        entries = value.get("tag")
        if not isinstance(entries, list) or any(not isinstance(e, dict) or not isinstance(e.get("key"), str) for e in entries):
            return None
        keys = [e["key"] for e in entries]
        if len(set(keys)) != len(keys):
            return None
        return {e["key"]: e.get("value") for e in entries}
    result = value.get("tags_all")
    return result if isinstance(result, dict) else None


def approved(approval, environment, commit, digest, address):
    if not isinstance(approval, dict) or set(approval) != {"environment", "commit", "sha256", "addresses"}:
        return False
    addresses = approval["addresses"]
    return (approval["environment"] == environment and approval["commit"] == commit
            and approval["sha256"] == digest and isinstance(addresses, list)
            and all(isinstance(a, str) for a in addresses) and address in addresses)



SNS_ADDRESS = "module.notifications.aws_sns_topic.alerts"
SNS_NAME = "cloud5-infra-dev-alerts"
SNS_ACCOUNT = "326553917564"
SNS_REGION = "eu-west-1"
SNS_ARN = f"arn:aws:sns:{SNS_REGION}:{SNS_ACCOUNT}:{SNS_NAME}"

SNS_KMS_ARN = (
    f"arn:aws:kms:{SNS_REGION}:{SNS_ACCOUNT}:"
    "key/e3457e7c-9593-498b-af07-d697ae114a45"
)

SNS_ALARM_NAMES = (
    "alb-5xx-high",
    "ec2-cpu-high",
    "healthy-hosts-low",
    "rds-storage-low",
)

OBSERVABILITY = {
    "dev": {
        "topic_name": SNS_NAME,
        "topic_arn": SNS_ARN,
        "kms_arn": SNS_KMS_ARN,
        "dashboard": "cloud5-infra-dev-operations",
        "alarms": {name: f"cloud5-infra-dev-{name}" for name in SNS_ALARM_NAMES},
    },
    "test": {
        "topic_name": "cloud5-infra-test-alerts",
        "topic_arn": "arn:aws:sns:eu-west-1:326553917564:cloud5-infra-test-alerts",
        "kms_arn": "arn:aws:kms:eu-west-1:326553917564:key/8f053e2f-9f84-4d50-8bf9-59d9cd147a83",
        "dashboard": "cloud5-infra-test-operations",
        "alarms": {name: f"cloud5-infra-test-{name}" for name in SNS_ALARM_NAMES},
    },
}


def expected_sns_policy(environment="dev"):
    config = OBSERVABILITY[environment]
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "AllowAccountTopicManagement",
                "Effect": "Allow",
                "Principal": {
                    "AWS": f"arn:aws:iam::{SNS_ACCOUNT}:root",
                },
                "Action": [
                    "sns:GetTopicAttributes",
                    "sns:SetTopicAttributes",
                    "sns:DeleteTopic",
                    "sns:Subscribe",
                    "sns:ListSubscriptionsByTopic",
                ],
                "Resource": config["topic_arn"],
            },
            {
                "Sid": "AllowProjectCloudWatchAlarms",
                "Effect": "Allow",
                "Principal": {
                    "Service": "cloudwatch.amazonaws.com",
                },
                "Action": "sns:Publish",
                "Resource": config["topic_arn"],
                "Condition": {
                    "StringEquals": {
                        "aws:SourceAccount": SNS_ACCOUNT,
                    },
                    "ArnEquals": {
                        "aws:SourceArn": [
                            f"arn:aws:cloudwatch:{SNS_REGION}:{SNS_ACCOUNT}:alarm:{name}"
                            for name in config["alarms"].values()
                        ],
                    },
                },
            },
        ],
    }


def canonical_policy(value):
    if isinstance(value, dict):
        return {
            key: canonical_policy(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return sorted(
            (canonical_policy(item) for item in value),
            key=lambda item: json.dumps(item, sort_keys=True),
        )
    return value


def verify_sns_topic(address, change, actions, environment):
    if environment not in OBSERVABILITY or address != SNS_ADDRESS:
        raise ValueError(f"{address}: invalid SNS scope")
    config = OBSERVABILITY[environment]

    if "delete" in actions or "create" not in actions:
        before = change.get("before")
        if not isinstance(before, dict) or before.get("name") != config["topic_name"]:
            raise ValueError(f"{address}: prior SNS name not verified")
        if before.get("arn") != config["topic_arn"]:
            raise ValueError(f"{address}: prior SNS ARN not verified")

    if "create" not in actions and "update" not in actions:
        return

    after = change.get("after")
    metadata = change.get("after_unknown")

    if not isinstance(after, dict) or not isinstance(metadata, dict):
        raise ValueError(f"{address}: SNS metadata missing")

    for field in ("name", "kms_master_key_id", "policy", "fifo_topic"):
        if unknown(metadata.get(field)):
            raise ValueError(f"{address}: SNS security field unknown")

    if after.get("name") != config["topic_name"]:
        raise ValueError(f"{address}: unexpected SNS topic name")

    if after.get("fifo_topic") is not False:
        raise ValueError(f"{address}: SNS topic must be standard")

    if after.get("kms_master_key_id") != config["kms_arn"]:
        raise ValueError(f"{address}: unapproved KMS key")

    try:
        policy = json.loads(after.get("policy", ""))
    except (ValueError, TypeError):
        raise ValueError(f"{address}: invalid SNS topic policy") from None

    if canonical_policy(policy) != canonical_policy(expected_sns_policy(environment)):
        raise ValueError(f"{address}: SNS topic policy not approved")


def verify_alarm_actions(address, change, environment):
    after = change.get("after")
    metadata = change.get("after_unknown")

    if not isinstance(after, dict) or not isinstance(metadata, dict):
        raise ValueError(f"{address}: alarm metadata missing")

    for field in (
        "actions_enabled",
        "alarm_actions",
        "ok_actions",
        "insufficient_data_actions",
    ):
        if unknown(metadata.get(field)):
            raise ValueError(f"{address}: alarm action is unknown")

    enabled = after.get("actions_enabled")

    if not isinstance(enabled, bool):
        raise ValueError(f"{address}: actions_enabled not verified")

    expected = [OBSERVABILITY[environment]["topic_arn"]] if enabled else []

    for field in ("alarm_actions", "ok_actions"):
        if field not in after:
            raise ValueError(f"{address}: alarm action field missing")

        actual = after[field]
        if actual is None:
            actual = []

        if actual != expected:
            raise ValueError(f"{address}: unapproved alarm destination")

    if after.get("insufficient_data_actions") not in (None, []):
        raise ValueError(f"{address}: unexpected insufficient-data action")


STORAGE_CHILDREN = {
    f"module.storage.{kind}.this": kind for kind in (
        "aws_s3_bucket_public_access_block", "aws_s3_bucket_ownership_controls",
        "aws_s3_bucket_versioning", "aws_s3_bucket_server_side_encryption_configuration",
        "aws_s3_bucket_lifecycle_configuration", "aws_s3_bucket_policy",
    )
}


def verify_greenfield_network(plan, resource, environment, required):
    """Recognize the audited TEST and PROD topologies; HCL hashes bind indexed expressions."""
    if environment not in ("test", "prod"):
        raise ValueError("Unsupported greenfield environment")
    nat_count = 1 if environment == "test" else 2
    root = Path(__file__).resolve().parents[2]
    hashes = {
        "modules/network/main.tf": "14a80fff87dd4437d2929db210b269d057baf74deb19512d9b5a4ed1e8d28a04",
        f"environments/{environment}/main.tf": "43ec68ae0f1afdf98be22a33e58df562ff4cca25d7dd8dd03d06de1b1ccfea38" if environment == "test" else "ca7b48a0bc9b9546339893252fa6186990b68a3a273d200dc916e8013c689ff7",
    }
    for path, expected in hashes.items():
        if hashlib.sha256((root / path).read_bytes().replace(b"\r\n", b"\n")).hexdigest() != expected:
            raise ValueError("audited network HCL contract changed")
    try:
        if plan["variables"]["nat_gateway_count"]["value"] != nat_count:
            raise ValueError("Unexpected NAT count")
        call = plan["configuration"]["root_module"]["module_calls"]["network"]
        if call["source"] != "../../modules/network" or set(call["expressions"]["nat_gateway_count"]["references"]) != {"var.nat_gateway_count"}:
            raise ValueError("network module inputs not verified")
        configs = call["module"]["resources"]
        refs = {
            "aws_route.public_internet": {"route_table_id": {"aws_route_table.public.id", "aws_route_table.public"}, "gateway_id": {"aws_internet_gateway.this.id", "aws_internet_gateway.this"}},
            "aws_route.private_app_internet": {"route_table_id": {"aws_route_table.private_app", "count.index"}, "nat_gateway_id": {"aws_nat_gateway.this", "var.nat_gateway_count", "count.index"}},
            "aws_route_table_association.public": {"subnet_id": {"aws_subnet.public", "count.index"}, "route_table_id": {"aws_route_table.public.id", "aws_route_table.public"}},
            "aws_route_table_association.private_app": {"subnet_id": {"aws_subnet.private_app", "count.index"}, "route_table_id": {"aws_route_table.private_app", "count.index"}},
            "aws_route_table_association.private_db": {"subnet_id": {"aws_subnet.private_db", "count.index"}, "route_table_id": {"aws_route_table.private_db.id", "aws_route_table.private_db"}},
        }
        for parent in ("aws_internet_gateway.this", "aws_route_table.public", "aws_route_table.private_app", "aws_route_table.private_db", "aws_subnet.public", "aws_subnet.private_app", "aws_subnet.private_db"):
            refs[parent] = {"vpc_id": {"aws_vpc.this.id", "aws_vpc.this"}}
        refs["aws_nat_gateway.this"] = {"subnet_id": {"aws_subnet.public", "count.index"}}
        for name, fields in refs.items():
            candidates = [r for r in configs if r.get("address") == name]
            if len(candidates) != 1:
                raise ValueError("network configuration resource missing")
            if name.startswith("aws_route.") or name.startswith("aws_route_table_association."):
                expected_keys = set(fields) | ({"destination_cidr_block"} if name.startswith("aws_route.") else set())
                if set(candidates[0].get("expressions", {})) != expected_keys:
                    raise ValueError("network configuration has unexpected expressions")
                if name.startswith("aws_route.") and candidates[0]["expressions"]["destination_cidr_block"].get("constant_value") != "0.0.0.0/0":
                    raise ValueError("network route destination expression changed")
            for field, expected in fields.items():
                if set(candidates[0]["expressions"][field]["references"]) != expected:
                    raise ValueError("network configuration references changed")
        counts = {"aws_route.private_app_internet": "var.availability_zones", "aws_route_table_association.public": "aws_subnet.public", "aws_route_table_association.private_app": "aws_subnet.private_app", "aws_route_table_association.private_db": "aws_subnet.private_db", "aws_nat_gateway.this": "var.nat_gateway_count"}
        for name, ref in counts.items():
            entry = [r for r in configs if r.get("address") == name]
            if len(entry) != 1 or set(entry[0]["count_expression"]["references"]) != {ref}:
                raise ValueError("network count expression changed")
    except (KeyError, TypeError, IndexError):
        raise ValueError("network configuration evidence missing") from None
    address = resource["address"]
    parent_specs = {
        "module.network.aws_vpc.this": ("aws_vpc", f"cloud5-infra-{environment}-vpc"),
        "module.network.aws_route_table.public": ("aws_route_table", f"cloud5-infra-{environment}-public-rt"),
        "module.network.aws_route_table.private_db": ("aws_route_table", f"cloud5-infra-{environment}-private-db-rt"),
        "module.network.aws_internet_gateway.this": ("aws_internet_gateway", f"cloud5-infra-{environment}-igw"),
    }
    for i in range(nat_count):
        parent_specs[f"module.network.aws_nat_gateway.this[{i}]"] = (
            "aws_nat_gateway",
            f"cloud5-infra-{environment}-nat-gateway-{i + 1}",
        )
    for i in range(2):
        parent_specs[f"module.network.aws_route_table.private_app[{i}]"] = ("aws_route_table", f"cloud5-infra-{environment}-private-app-{i + 1}-rt")
        for tier, label in (("public", "public"), ("private_app", "private-app"), ("private_db", "private-db")):
            parent_specs[f"module.network.aws_subnet.{tier}[{i}]"] = ("aws_subnet", f"cloud5-infra-{environment}-{label}-{i + 1}")
    parent_changes = {}
    for parent_address, (kind, name) in parent_specs.items():
        found = [r for r in plan["resource_changes"] if r.get("address") == parent_address and r.get("type") == kind and r.get("mode") == "managed"]
        if len(found) != 1 or found[0].get("change", {}).get("actions") not in (["create"], ["no-op"]):
            raise ValueError(f"{address}: audited parent absent or has unsupported actions")
        change = found[0]["change"]
        after, metadata = change.get("after"), change.get("after_unknown")
        parent_tags = tags(after, kind)
        if not isinstance(metadata, dict) or any(unknown(metadata.get(k)) for k in ("tags", "tags_all")) or parent_tags is None or any(parent_tags.get(k) != v for k, v in {**required, "Name": name}.items()):
            raise ValueError(f"{address}: audited parent ownership not verified")
        parent_changes[parent_address] = change
    nat_instances = [r for r in plan["resource_changes"] if r.get("mode") == "managed" and r.get("type") == "aws_nat_gateway" and r.get("address", "").startswith("module.network.aws_nat_gateway.this[")]
    if len(nat_instances) != nat_count or {
        r.get("address") for r in nat_instances
    } != {
        f"module.network.aws_nat_gateway.this[{i}]"
        for i in range(nat_count)
    }:
        raise ValueError(f"{address}: Greenfield NAT topology not verified")
    child = resource["change"]
    if child.get("actions") != ["create"] or not isinstance(child.get("after"), dict) or not isinstance(child.get("after_unknown"), dict):
        raise ValueError(f"{address}: not an auditable greenfield creation")
    after, metadata = child["after"], child["after_unknown"]
    if resource["type"] == "aws_route_table_association":
        match = re.fullmatch(r"module\.network\.aws_route_table_association\.(public|private_app|private_db)\[([01])\]", address)
        if not match:
            raise ValueError(f"{address}: audited association address invalid")
        tier, index = match.group(1), int(match.group(2))
        parent_addresses = (
            f"module.network.aws_route_table.private_app[{index}]" if tier == "private_app" else f"module.network.aws_route_table.{tier}",
            f"module.network.aws_subnet.{tier}[{index}]",
        )
        expected_fields = ("route_table_id", "subnet_id")
    elif address == "module.network.aws_route.public_internet":
        parent_addresses = ("module.network.aws_route_table.public", "module.network.aws_internet_gateway.this")
        expected_fields = ("route_table_id", "gateway_id")
    else:
        index = int(re.fullmatch(r"module\.network\.aws_route\.private_app_internet\[([01])\]", address).group(1))
        parent_addresses = (f"module.network.aws_route_table.private_app[{index}]", f"module.network.aws_nat_gateway.this[{0 if nat_count == 1 else index}]")
        expected_fields = ("route_table_id", "nat_gateway_id")
    for field, parent_address in zip(expected_fields, parent_addresses):
        parent_change = parent_changes[parent_address]
        parent_after = parent_change["after"]
        if metadata.get(field) is True:
            if after.get(field) not in (None, "") or parent_change.get("actions") != ["create"]:
                raise ValueError(f"{address}: unknown network link is not tied to a created parent")
        elif unknown(metadata.get(field)) or not parent_after.get("id") or after.get(field) != parent_after["id"]:
            raise ValueError(f"{address}: known network link does not match its owned parent")
    if resource["type"] == "aws_route":
        other = "nat_gateway_id" if expected_fields[1] == "gateway_id" else "gateway_id"
        if after.get(other) not in (None, "") or unknown(metadata.get(other)):
            raise ValueError(f"{address}: unexpected additional route target")
    if resource["type"] == "aws_route" and (after.get("destination_cidr_block") != "0.0.0.0/0" or unknown(metadata.get("destination_cidr_block"))):
        raise ValueError(f"{address}: route destination unknown or invalid")
    for key in ("egress_only_gateway_id", "transit_gateway_id", "vpc_endpoint_id", "vpc_peering_connection_id", "destination_ipv6_cidr_block", "destination_prefix_list_id"):
        if after.get(key) not in (None, "") or unknown(metadata.get(key)):
            raise ValueError(f"{address}: alternative route target not verified")


def verify_network_child(plan, resource, environment, required, approval, commit, digest):
    address, kind, change = resource["address"], resource["type"], resource["change"]
    route = "module.network.aws_route."
    association = "module.network.aws_route_table_association."
    match = re.fullmatch(r"module\.network\.aws_route_table_association\.(public|private_app|private_db)\[([01])\]", address)
    private_route = re.fullmatch(r"module\.network\.aws_route\.private_app_internet\[([01])\]", address)
    if address == route + "public_internet":
        table, target, field = "module.network.aws_route_table.public", "module.network.aws_internet_gateway.this", "gateway_id"
    elif private_route:
        index = int(private_route.group(1))
        nat_addresses = {r.get("address") for r in plan["resource_changes"] if r.get("type") == "aws_nat_gateway" and r.get("address") in {"module.network.aws_nat_gateway.this[0]", "module.network.aws_nat_gateway.this[1]"}}
        if nat_addresses not in ({"module.network.aws_nat_gateway.this[0]"}, {"module.network.aws_nat_gateway.this[0]", "module.network.aws_nat_gateway.this[1]"}):
            raise ValueError(f"{address}: NAT topology not verified")
        nat_index = 0 if len(nat_addresses) == 1 else index
        table, target, field = f"module.network.aws_route_table.private_app[{index}]", f"module.network.aws_nat_gateway.this[{nat_index}]", "nat_gateway_id"
    elif match:
        tier, index = match.group(1), int(match.group(2))
        table = f"module.network.aws_route_table.private_app[{index}]" if tier == "private_app" else f"module.network.aws_route_table.{tier}"
        target, field = f"module.network.aws_subnet.{tier}[{index}]", "subnet_id"
    else:
        raise ValueError(f"{address}: unexpected network child")
    if kind != ("aws_route_table_association" if match else "aws_route"):
        raise ValueError(f"{address}: invalid network child type")
    if "delete" in change["actions"] and not approved(approval, environment, commit, digest, address):
        raise ValueError(f"{address}: deletion or replacement not specifically approved")
    def parent(address_to_find, expected_type, side):
        found = [r for r in plan["resource_changes"] if r.get("address") == address_to_find and r.get("type") == expected_type and r.get("mode") == "managed"]
        if len(found) != 1 or not isinstance(found[0].get("change"), dict):
            raise ValueError(f"{address}: network parent missing or ambiguous")
        record = found[0]["change"]
        value = record.get(side)
        if not isinstance(value, dict) or tags(value, expected_type) is None or any(tags(value, expected_type).get(k) != v for k, v in required.items()):
            raise ValueError(f"{address}: network parent ownership not verified")
        if side == "after" and (not isinstance(record.get("after_unknown"), dict) or any(unknown(record["after_unknown"].get(k)) for k in ("id", "vpc_id", "subnet_id", "tags", "tags_all"))):
            raise ValueError(f"{address}: network parent identifiers unknown")
        return value
    actions = change["actions"]
    for side in (["before"] if "delete" in actions or "create" not in actions else []) + (["after"] if "create" in actions or "update" in actions else []):
        child = change.get(side)
        if not isinstance(child, dict):
            raise ValueError(f"{address}: network child data missing")
        alternate_targets = ("gateway_id", "nat_gateway_id", "egress_only_gateway_id", "transit_gateway_id", "vpc_endpoint_id", "vpc_peering_connection_id", "destination_ipv6_cidr_block", "destination_prefix_list_id")
        if side == "after" and (not isinstance(change.get("after_unknown"), dict) or any(unknown(change["after_unknown"].get(k)) for k in ("route_table_id", field, "destination_cidr_block") + (alternate_targets if not match else ()))):
            if environment not in ("test", "prod"):
                raise ValueError(f"{address}: network identifiers unknown")
            verify_greenfield_network(plan, resource, environment, required)
            continue
        table_value = parent(table, "aws_route_table", side)
        target_type = "aws_subnet" if match else "aws_nat_gateway" if private_route else "aws_internet_gateway"
        target_value = parent(target, target_type, side)
        vpc = parent("module.network.aws_vpc.this", "aws_vpc", side)
        if not vpc.get("id") or table_value.get("vpc_id") != vpc["id"] or not table_value.get("id") or child.get("route_table_id") != table_value["id"] or not target_value.get("id") or child.get(field) != target_value["id"]:
            raise ValueError(f"{address}: network parent relation not verified")
        if target_type in {"aws_subnet", "aws_internet_gateway"} and target_value.get("vpc_id") != vpc["id"]:
            raise ValueError(f"{address}: target VPC not verified")
        if private_route:
            subnet = parent(f"module.network.aws_subnet.public[{nat_index}]", "aws_subnet", side)
            if subnet.get("vpc_id") != vpc["id"] or not subnet.get("id") or target_value.get("subnet_id") != subnet["id"]:
                raise ValueError(f"{address}: NAT subnet not verified")
        if not match and (child.get("destination_cidr_block") != "0.0.0.0/0" or any(child.get(k) not in (None, "") for k in alternate_targets if k != field)):
            raise ValueError(f"{address}: route destination not verified")


def verify_storage_child(plan, resource, environment, required, approval, commit, digest):
    address, kind, change = resource["address"], resource["type"], resource["change"]
    if STORAGE_CHILDREN.get(address) != kind:
        raise ValueError(f"{address}: unexpected storage child")
    actions = change["actions"]
    if "delete" in actions and not approved(approval, environment, commit, digest, address):
        raise ValueError(f"{address}: deletion or replacement not specifically approved")
    parents = [r for r in plan["resource_changes"] if r.get("address") == "module.storage.aws_s3_bucket.this" and r.get("type") == "aws_s3_bucket" and r.get("mode") == "managed"]
    if len(parents) != 1 or not isinstance(parents[0].get("change"), dict):
        raise ValueError(f"{address}: storage parent missing or ambiguous")
    bucket = f"cloud5-infra-{environment}-storage-326553917564"
    sides = (["before"] if "delete" in actions or "create" not in actions else []) + (["after"] if "create" in actions or "update" in actions else [])
    for side in sides:
        child, parent = change.get(side), parents[0]["change"].get(side)
        if not isinstance(child, dict) or not isinstance(parent, dict):
            raise ValueError(f"{address}: storage data missing")
        if side == "after":
            child_unknown = change.get("after_unknown")
            parent_unknown = parents[0]["change"].get("after_unknown")
            if not isinstance(child_unknown, dict) or not isinstance(parent_unknown, dict) or any(unknown(parent_unknown.get(k)) for k in ("bucket", "force_destroy", "tags", "tags_all")):
                raise ValueError(f"{address}: parent security fields unknown")
            field = {"aws_s3_bucket_policy": "policy", "aws_s3_bucket_public_access_block": "block_public_acls", "aws_s3_bucket_versioning": "versioning_configuration", "aws_s3_bucket_ownership_controls": "rule", "aws_s3_bucket_server_side_encryption_configuration": "rule", "aws_s3_bucket_lifecycle_configuration": "rule"}[kind]
            version_unknown = child_unknown.get("versioning_configuration")
            if kind == "aws_s3_bucket_versioning" and isinstance(version_unknown, list) and len(version_unknown) == 1 and isinstance(version_unknown[0], dict):
                field_unknown = unknown(version_unknown[0].get("status"))
            else:
                field_unknown = unknown(child_unknown.get(field))
            if unknown(child_unknown.get("bucket")) or field_unknown or (kind == "aws_s3_bucket_public_access_block" and any(unknown(child_unknown.get(k)) for k in ("block_public_policy", "ignore_public_acls", "restrict_public_buckets"))):
                raise ValueError(f"{address}: child security fields unknown")
        parent_tags = tags(parent, "aws_s3_bucket")
        if parent.get("bucket") != bucket or parent.get("force_destroy") is not False or child.get("bucket") != bucket or parent_tags is None or any(parent_tags.get(k) != v for k, v in required.items()):
            raise ValueError(f"{address}: storage parent not verified")
        if kind == "aws_s3_bucket_public_access_block":
            valid = all(child.get(k) is True for k in ("block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets"))
        elif kind == "aws_s3_bucket_ownership_controls":
            valid = len(child.get("rule") or []) == 1 and child["rule"][0].get("object_ownership") == "BucketOwnerEnforced"
        elif kind == "aws_s3_bucket_versioning":
            valid = len(child.get("versioning_configuration") or []) == 1 and child["versioning_configuration"][0].get("status") == "Enabled"
        elif kind == "aws_s3_bucket_server_side_encryption_configuration":
            rules = child.get("rule") or []
            valid = len(rules) == 1 and len(rules[0].get("apply_server_side_encryption_by_default") or []) == 1 and rules[0]["apply_server_side_encryption_by_default"][0].get("sse_algorithm") == "AES256" and not rules[0]["apply_server_side_encryption_by_default"][0].get("kms_master_key_id")
        elif kind == "aws_s3_bucket_lifecycle_configuration":
            rules = child.get("rule") or []
            lifecycle_filter = rules[0].get("filter") if len(rules) == 1 else None
            unfiltered = (lifecycle_filter is None or lifecycle_filter == [] or
                          (isinstance(lifecycle_filter, list) and len(lifecycle_filter) == 1
                           and isinstance(lifecycle_filter[0], dict)
                           and set(lifecycle_filter[0]) <= {"prefix", "and", "tag", "object_size_greater_than", "object_size_less_than"}
                           and lifecycle_filter[0].get("prefix") == ""
                           and lifecycle_filter[0].get("and") in (None, [])
                           and lifecycle_filter[0].get("tag") in (None, [])
                           and lifecycle_filter[0].get("object_size_greater_than") is None
                           and lifecycle_filter[0].get("object_size_less_than") is None))
            valid = (len(rules) == 1 and rules[0].get("id") == "expire-old-versions-and-incomplete-uploads"
                     and rules[0].get("status") == "Enabled"
                     and not rules[0].get("expiration") and not rules[0].get("transition") and not rules[0].get("noncurrent_version_transition")
                     and unfiltered
                     and len(rules[0].get("noncurrent_version_expiration") or []) == 1
                     and rules[0]["noncurrent_version_expiration"][0].get("noncurrent_days") == 90
                     and len(rules[0].get("abort_incomplete_multipart_upload") or []) == 1
                     and rules[0]["abort_incomplete_multipart_upload"][0].get("days_after_initiation") == 7)
        else:
            expected = {"Version": "2012-10-17", "Statement": [{"Sid": "DenyInsecureTransport", "Effect": "Deny", "Principal": "*", "Action": "s3:*", "Resource": [f"arn:aws:s3:::{bucket}", f"arn:aws:s3:::{bucket}/*"], "Condition": {"Bool": {"aws:SecureTransport": "false"}}}]}
            try:
                valid = canonical_policy(json.loads(child.get("policy", ""))) == canonical_policy(expected)
            except (TypeError, ValueError):
                valid = False
        if not valid:
            raise ValueError(f"{address}: storage configuration not verified")


def validate_plan(plan, environment, commit, digest, approval=None):
    if environment not in {"dev", "test", "prod"} or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("invalid environment or commit")
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("invalid plan digest")
    if not isinstance(plan, dict) or not isinstance(plan.get("resource_changes"), list):
        raise ValueError("resource changes missing")
    required = {"Owner": "drghassen", "Project": "terraform-cloud-project", "Environment": environment, "ManagedBy": "Terraform"}
    for resource in plan["resource_changes"]:
        if resource.get("mode") == "data":
            continue
        if resource.get("mode") != "managed":
            raise ValueError("unrecognized resource mode")
        address = resource.get("address")
        if not isinstance(address, str):
            raise ValueError("resource address missing")
        change = resource.get("change")
        if not isinstance(change, dict):
            raise ValueError(f"{address}: change missing")
        if change.get("importing") is not None or resource.get("previous_address") is not None:
            raise ValueError(f"{address}: import and move require separate review")
        actions = change.get("actions")
        if actions == ["no-op"]:
            continue
        if actions not in (["create"], ["update"], ["delete"], ["delete", "create"], ["create", "delete"]):
            raise ValueError(f"{address}: unsupported actions")
        base = INDEX.sub("", address)
        resource_type = resource.get("type")
        if address.startswith("module.network.aws_route.") or address.startswith("module.network.aws_route_table_association."):
            verify_network_child(plan, resource, environment, required, approval, commit, digest)
            continue
        if address in STORAGE_CHILDREN:
            verify_storage_child(plan, resource, environment, required, approval, commit, digest)
            continue
        if address == "module.security.aws_iam_role.web_instance":
            if resource_type != "aws_iam_role":
                raise ValueError(f"{address}: invalid instance role type")
            if "delete" in actions and not approved(approval, environment, commit, digest, address):
                raise ValueError(f"{address}: deletion or replacement not specifically approved")
            expected_name = f"cloud5-infra-{environment}-web-instance-role"
            expected_trust = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "ec2.amazonaws.com"}, "Action": "sts:AssumeRole"}]}
            sides = (["before"] if "delete" in actions or "create" not in actions else []) + (["after"] if "create" in actions or "update" in actions else [])
            for side in sides:
                value = change.get(side)
                role_tags = tags(value, resource_type)
                try:
                    trust = canonical_policy(json.loads(value.get("assume_role_policy", "")))
                except (AttributeError, TypeError, ValueError):
                    trust = None
                if (not isinstance(value, dict) or value.get("name") != expected_name
                    or trust != canonical_policy(expected_trust) or role_tags is None
                    or any(role_tags.get(k) != v for k, v in required.items())):
                    raise ValueError(f"{address}: instance role ownership or trust not verified")
                if side == "after":
                    metadata = change.get("after_unknown")
                    if not isinstance(metadata, dict) or any(unknown(metadata.get(k)) for k in ("name", "assume_role_policy", "tags", "tags_all")):
                        raise ValueError(f"{address}: instance role security fields unknown")
            continue
        if address == "module.security.aws_iam_instance_profile.web_instance":
            if resource_type != "aws_iam_instance_profile":
                raise ValueError(f"{address}: invalid instance profile type")
            if "delete" in actions and not approved(approval, environment, commit, digest, address):
                raise ValueError(f"{address}: deletion or replacement not specifically approved")
            expected_name = f"cloud5-infra-{environment}-web-instance-profile"
            expected_role = f"cloud5-infra-{environment}-web-instance-role"
            sides = (["before"] if "delete" in actions or "create" not in actions else []) + (["after"] if "create" in actions or "update" in actions else [])
            for side in sides:
                value = change.get(side)
                profile_tags = tags(value, resource_type)
                if (not isinstance(value, dict) or value.get("name") != expected_name or value.get("role") != expected_role
                    or profile_tags is None or any(profile_tags.get(k) != v for k, v in required.items())):
                    raise ValueError(f"{address}: instance profile ownership or role not verified")
                if side == "after":
                    metadata = change.get("after_unknown")
                    if not isinstance(metadata, dict) or any(unknown(metadata.get(k)) for k in ("name", "role", "tags", "tags_all")):
                        raise ValueError(f"{address}: instance profile security fields unknown")
            continue
        if address == "module.security.aws_iam_role_policy_attachment.systems_manager":
            if resource_type != "aws_iam_role_policy_attachment":
                raise ValueError(f"{address}: invalid attachment type")
            if "delete" in actions and not approved(approval, environment, commit, digest, address):
                raise ValueError(f"{address}: deletion or replacement not specifically approved")
            parents = [r for r in plan["resource_changes"] if r.get("address") == "module.security.aws_iam_role.web_instance" and r.get("mode") == "managed" and r.get("type") == "aws_iam_role"]
            if len(parents) != 1 or not isinstance(parents[0].get("change"), dict):
                raise ValueError(f"{address}: parent role missing or ambiguous")
            sides = (["before"] if "delete" in actions or "create" not in actions else []) + (["after"] if "create" in actions or "update" in actions else [])
            expected_role = f"cloud5-infra-{environment}-web-instance-role"
            for side in sides:
                child = change.get(side)
                parent = parents[0]["change"].get(side)
                if side == "after":
                    child_unknown = change.get("after_unknown")
                    parent_unknown = parents[0]["change"].get("after_unknown")
                    if not isinstance(child_unknown, dict) or not isinstance(parent_unknown, dict) or any(unknown(child_unknown.get(k)) for k in ("role", "policy_arn")) or any(unknown(parent_unknown.get(k)) for k in ("name", "tags", "tags_all")):
                        raise ValueError(f"{address}: security fields unknown")
                parent_tags = tags(parent, "aws_iam_role")
                try:
                    parent_trust = canonical_policy(json.loads(parent.get("assume_role_policy", "")))
                except (AttributeError, TypeError, ValueError):
                    parent_trust = None
                expected_trust = canonical_policy({"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "ec2.amazonaws.com"}, "Action": "sts:AssumeRole"}]})
                if (not isinstance(child, dict) or not isinstance(parent, dict) or child.get("role") != expected_role
                    or parent.get("name") != expected_role or child.get("policy_arn") != "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
                    or parent_trust != expected_trust or parent_tags is None or any(parent_tags.get(k) != v for k, v in required.items())):
                    raise ValueError(f"{address}: parent role or policy not verified")
            continue
        if base == "module.compute.aws_autoscaling_policy.cpu_target" and resource_type == "aws_autoscaling_policy":
            if "delete" in actions and not approved(approval, environment, commit, digest, address):
                raise ValueError(f"{address}: deletion or replacement not specifically approved")
            parents = [r for r in plan["resource_changes"] if r.get("address") == "module.compute.aws_autoscaling_group.web" and r.get("type") == "aws_autoscaling_group"]
            if len(parents) != 1 or not isinstance(parents[0].get("change"), dict):
                raise ValueError(f"{address}: parent group is missing or ambiguous")
            for side in (["before"] if "delete" in actions or "create" not in actions else []) + (["after"] if "create" in actions or "update" in actions else []):
                child = change.get(side)
                parent = parents[0]["change"].get(side)
                if side == "after" and (unknown(change.get("after_unknown", {}).get("autoscaling_group_name")) or unknown(parents[0]["change"].get("after_unknown", {}).get("name"))):
                    raise ValueError(f"{address}: parent name is unknown")
                parent_tags = tags(parent, "aws_autoscaling_group")
                if not isinstance(child, dict) or not isinstance(parent, dict) or not child.get("autoscaling_group_name") or child["autoscaling_group_name"] != parent.get("name") or parent_tags is None or any(parent_tags.get(k) != v for k, v in required.items()):
                    raise ValueError(f"{address}: parent group or tags not verified")
            continue
        # Only explicitly configured environments can manage monitoring.
        if base == "module.monitoring.aws_cloudwatch_dashboard.operations":
            if environment not in OBSERVABILITY or resource_type != "aws_cloudwatch_dashboard":
                raise ValueError(f"{address}: invalid dashboard scope")
            if address != base:
                raise ValueError(f"{address}: unexpected dashboard address")
            if "delete" in actions and not approved(approval, environment, commit, digest, address):
                raise ValueError(f"{address}: dashboard deletion not approved")
            expected_name = OBSERVABILITY[environment]["dashboard"]
            sides = []
            if "delete" in actions or "create" not in actions:
                sides.append("before")
            if "create" in actions or "update" in actions:
                sides.append("after")
            for side in sides:
                value = change.get(side)
                if not isinstance(value, dict) or value.get("dashboard_name") != expected_name:
                    raise ValueError(f"{address}: dashboard ownership not verified")
                if side == "after":
                    metadata = change.get("after_unknown")
                    if not isinstance(metadata, dict) or unknown(metadata.get("dashboard_name")):
                        raise ValueError(f"{address}: dashboard name is unknown")
            continue

        if base == "module.monitoring.aws_cloudwatch_metric_alarm.this":
            if environment not in OBSERVABILITY or resource_type != "aws_cloudwatch_metric_alarm":
                raise ValueError(f"{address}: invalid alarm scope")
            expected_names = {
                f'{base}["{key}"]': name
                for key, name in OBSERVABILITY[environment]["alarms"].items()
            }
            expected_name = expected_names.get(address)
            if expected_name is None:
                raise ValueError(f"{address}: unexpected alarm address")
            sides = []
            if "delete" in actions or "create" not in actions:
                sides.append("before")
            if "create" in actions or "update" in actions:
                sides.append("after")
            for side in sides:
                value = change.get(side)
                if not isinstance(value, dict) or value.get("alarm_name") != expected_name:
                    raise ValueError(f"{address}: alarm name not verified")
                if side == "after":
                    metadata = change.get("after_unknown")
                    if not isinstance(metadata, dict) or unknown(metadata.get("alarm_name")):
                        raise ValueError(f"{address}: alarm name is unknown")

        if base == SNS_ADDRESS:
            if resource_type != "aws_sns_topic":
                raise ValueError(f"{address}: invalid SNS resource type")
            verify_sns_topic(address, change, actions, environment)

        if base == "module.monitoring.aws_cloudwatch_metric_alarm.this":
            if "create" in actions or "update" in actions:
                verify_alarm_actions(address, change, environment)

        if ALLOWED.get(base) != resource_type:
            raise ValueError(f"{address}: outside the verified taggable scope")
        if "delete" in actions and not approved(approval, environment, commit, digest, address):
            raise ValueError(f"{address}: deletion or replacement not specifically approved")
        if "create" not in actions or "delete" in actions:
            before = tags(change.get("before"), resource_type)
            if before is None or any(before.get(k) != v for k, v in required.items()):
                raise ValueError(f"{address}: prior ownership not verified")
        if "create" in actions or "update" in actions:
            after_unknown = change.get("after_unknown")
            if not isinstance(after_unknown, dict):
                raise ValueError(f"{address}: unknown metadata missing")
            field = "tag" if resource_type == "aws_autoscaling_group" else "tags_all"
            if unknown(after_unknown.get(field, False)) or unknown(after_unknown.get("tags", False)):
                raise ValueError(f"{address}: tags are unknown")
            after = tags(change.get("after"), resource_type)
            if after is None or any(after.get(k) != v for k, v in required.items()):
                raise ValueError(f"{address}: mandatory tags not verified")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--environment", required=True, choices=("dev", "test", "prod"))
    parser.add_argument("--plan", required=True)
    args = parser.parse_args()
    commit = os.environ.get("GITHUB_SHA", "")
    with open(args.plan, "rb") as binary:
        digest = hashlib.file_digest(binary, "sha256").hexdigest()
    checked_out = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    if commit != checked_out:
        raise ValueError("checked out commit does not match workflow commit")
    raw = os.environ.get("TERRAFORM_DESTRUCTION_APPROVAL", "")
    approval = json.loads(raw) if raw else None
    plan_path = Path(args.plan).resolve(strict=True)
    environment_dir = Path(__file__).resolve().parents[2] / "environments" / args.environment
    shown = subprocess.run(["terraform", f"-chdir={environment_dir}", "show", "-json", str(plan_path)], capture_output=True, text=True, check=True)
    validate_plan(json.loads(shown.stdout), args.environment, commit, digest, approval)
    with open(args.plan, "rb") as binary:
        if hashlib.file_digest(binary, "sha256").hexdigest() != digest:
            raise ValueError("plan changed during validation")
    print(f"Ownership gate passed for {args.environment} commit {commit} plan {digest}.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f"Ownership gate rejected plan: {exc}", file=sys.stderr)
        sys.exit(1)
