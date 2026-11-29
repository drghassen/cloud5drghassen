import copy
import unittest
from pathlib import Path
from unittest.mock import patch

from check_plan_ownership import validate_plan

COMMIT = "a" * 40
DIGEST = "b" * 64
TAGS = {"Owner": "drghassen", "Project": "terraform-cloud-project", "Environment": "test", "ManagedBy": "Terraform"}


def item(address, kind, values):
    return {"mode": "managed", "address": address, "type": kind, "change": {"actions": ["create"], "before": None, "after": values, "after_unknown": {}}}


def fixture():
    return {"resource_changes": [
        item("module.network.aws_vpc.this", "aws_vpc", {"id": "vpc-1", "tags_all": dict(TAGS)}),
        item("module.network.aws_route_table.public", "aws_route_table", {"id": "rtb-1", "vpc_id": "vpc-1", "tags_all": dict(TAGS)}),
        item("module.network.aws_internet_gateway.this", "aws_internet_gateway", {"id": "igw-1", "vpc_id": "vpc-1", "tags_all": dict(TAGS)}),
        item("module.network.aws_subnet.public[0]", "aws_subnet", {"id": "subnet-1", "vpc_id": "vpc-1", "tags_all": dict(TAGS)}),
        item("module.network.aws_route.public_internet", "aws_route", {"route_table_id": "rtb-1", "gateway_id": "igw-1", "destination_cidr_block": "0.0.0.0/0"}),
        item("module.network.aws_route_table_association.public[0]", "aws_route_table_association", {"route_table_id": "rtb-1", "subnet_id": "subnet-1"}),
    ]}


class NetworkOwnershipTest(unittest.TestCase):
    def check(self, plan, approval=None):
        validate_plan(plan, "test", COMMIT, DIGEST, approval)

    def test_owned_known_route_and_association(self):
        self.check(fixture())

    def test_private_routes_and_nat_topology(self):
        plan = fixture()
        plan["resource_changes"] += [
            item("module.network.aws_subnet.public[1]", "aws_subnet", {"id": "subnet-2", "vpc_id": "vpc-1", "tags_all": dict(TAGS)}),
            item("module.network.aws_route_table.private_app[0]", "aws_route_table", {"id": "rtb-private-0", "vpc_id": "vpc-1", "tags_all": dict(TAGS)}),
            item("module.network.aws_route_table.private_app[1]", "aws_route_table", {"id": "rtb-private-1", "vpc_id": "vpc-1", "tags_all": dict(TAGS)}),
            item("module.network.aws_nat_gateway.this[0]", "aws_nat_gateway", {"id": "nat-0", "subnet_id": "subnet-1", "tags_all": dict(TAGS)}),
            item("module.network.aws_route.private_app_internet[0]", "aws_route", {"route_table_id": "rtb-private-0", "nat_gateway_id": "nat-0", "destination_cidr_block": "0.0.0.0/0"}),
            item("module.network.aws_route.private_app_internet[1]", "aws_route", {"route_table_id": "rtb-private-1", "nat_gateway_id": "nat-0", "destination_cidr_block": "0.0.0.0/0"}),
        ]
        self.check(plan)
        changed = copy.deepcopy(plan)
        changed["resource_changes"][-1]["change"]["after"]["route_table_id"] = "rtb-private-0"
        with self.assertRaises(ValueError): self.check(changed)

    def test_audited_unknown_greenfield_links(self, build_only=False):
        def tagged(address, kind, name):
            return item(address, kind, {"tags_all": {**TAGS, "Name": name}})

        parent_specs = [
            ("aws_vpc.this", "aws_vpc", "cloud5-infra-test-vpc"),
            ("aws_route_table.public", "aws_route_table", "cloud5-infra-test-public-rt"),
            ("aws_route_table.private_db", "aws_route_table", "cloud5-infra-test-private-db-rt"),
            ("aws_internet_gateway.this", "aws_internet_gateway", "cloud5-infra-test-igw"),
            ("aws_nat_gateway.this[0]", "aws_nat_gateway", "cloud5-infra-test-nat-gateway-1"),
        ]
        for i in range(2):
            parent_specs.append((f"aws_route_table.private_app[{i}]", "aws_route_table", f"cloud5-infra-test-private-app-{i + 1}-rt"))
            for tier, label in (("public", "public"), ("private_app", "private-app"), ("private_db", "private-db")):
                parent_specs.append((f"aws_subnet.{tier}[{i}]", "aws_subnet", f"cloud5-infra-test-{label}-{i + 1}"))
        resources = [tagged("module.network." + a, t, n) for a, t, n in parent_specs]
        for i in range(2):
            for tier in ("public", "private_app", "private_db"):
                child = item(f"module.network.aws_route_table_association.{tier}[{i}]", "aws_route_table_association", {})
                child["change"]["after_unknown"] = {"route_table_id": True, "subnet_id": True}
                resources.append(child)
            child = item(f"module.network.aws_route.private_app_internet[{i}]", "aws_route", {"destination_cidr_block": "0.0.0.0/0"})
            child["change"]["after_unknown"] = {"route_table_id": True, "nat_gateway_id": True}
            resources.append(child)
        child = item("module.network.aws_route.public_internet", "aws_route", {"destination_cidr_block": "0.0.0.0/0"})
        child["change"]["after_unknown"] = {"route_table_id": True, "gateway_id": True}
        resources.append(child)
        definitions = {
            "aws_route.public_internet": {"route_table_id": ["aws_route_table.public.id", "aws_route_table.public"], "gateway_id": ["aws_internet_gateway.this.id", "aws_internet_gateway.this"]},
            "aws_route.private_app_internet": {"route_table_id": ["aws_route_table.private_app", "count.index"], "nat_gateway_id": ["aws_nat_gateway.this", "var.nat_gateway_count", "count.index"]},
            "aws_route_table_association.public": {"subnet_id": ["aws_subnet.public", "count.index"], "route_table_id": ["aws_route_table.public.id", "aws_route_table.public"]},
            "aws_route_table_association.private_app": {"subnet_id": ["aws_subnet.private_app", "count.index"], "route_table_id": ["aws_route_table.private_app", "count.index"]},
            "aws_route_table_association.private_db": {"subnet_id": ["aws_subnet.private_db", "count.index"], "route_table_id": ["aws_route_table.private_db.id", "aws_route_table.private_db"]},
        }
        for parent in ("aws_internet_gateway.this", "aws_route_table.public", "aws_route_table.private_app", "aws_route_table.private_db", "aws_subnet.public", "aws_subnet.private_app", "aws_subnet.private_db"):
            definitions[parent] = {"vpc_id": ["aws_vpc.this.id", "aws_vpc.this"]}
        definitions["aws_nat_gateway.this"] = {"subnet_id": ["aws_subnet.public", "count.index"]}
        counts = {"aws_route.private_app_internet": "var.availability_zones", "aws_route_table_association.public": "aws_subnet.public", "aws_route_table_association.private_app": "aws_subnet.private_app", "aws_route_table_association.private_db": "aws_subnet.private_db", "aws_nat_gateway.this": "var.nat_gateway_count"}
        config = []
        for address, fields in definitions.items():
            expressions = {k: {"references": v} for k, v in fields.items()}
            if address.startswith("aws_route."):
                expressions["destination_cidr_block"] = {"constant_value": "0.0.0.0/0"}
            config.append({"address": address, "expressions": expressions, **({"count_expression": {"references": [counts[address]]}} if address in counts else {})})
        plan = {"resource_changes": resources, "variables": {"nat_gateway_count": {"value": 1}}, "configuration": {"root_module": {"module_calls": {"network": {"source": "../../modules/network", "expressions": {"nat_gateway_count": {"references": ["var.nat_gateway_count"]}}, "module": {"resources": config}}}}}}
        if build_only:
            return plan
        self.check(plan)
        altered = copy.deepcopy(plan)
        altered["configuration"]["root_module"]["module_calls"]["network"]["module"]["resources"][1]["expressions"]["nat_gateway_id"]["references"].append("module.foreign.id")
        with self.assertRaises(ValueError): self.check(altered)
        altered = copy.deepcopy(plan)
        altered["resource_changes"][-1]["change"]["after"]["gateway_id"] = "igw-foreign"
        with self.assertRaises(ValueError): self.check(altered)
        altered = copy.deepcopy(plan)
        altered["resource_changes"][0]["change"]["after"]["tags_all"]["Environment"] = "dev"
        with self.assertRaises(ValueError): self.check(altered)
        with patch.object(Path, "read_bytes", return_value=b"changed conditional expression"):
            with self.assertRaises(ValueError): self.check(plan)
        changed = copy.deepcopy(plan)
        changed["resource_changes"][-3]["change"]["after"]["subnet_id"] = "subnet-2"
        with self.assertRaises(ValueError): self.check(changed)

    def test_audited_mixed_existing_parents_and_created_nat(self):
        plan = self.test_audited_unknown_greenfield_links(build_only=True)
        for resource in plan["resource_changes"]:
            if resource["address"] in {"module.network.aws_nat_gateway.this[0]", "module.network.aws_internet_gateway.this"}:
                continue
            if resource["address"] in {
                "module.network.aws_route.private_app_internet[0]",
                "module.network.aws_route.private_app_internet[1]",
                "module.network.aws_route.public_internet",
            }:
                continue
            if resource["type"] in {"aws_route_table_association", "aws_route"}:
                resource["change"]["actions"] = ["no-op"]
                resource["change"]["before"] = copy.deepcopy(resource["change"]["after"])
                continue
            resource["change"]["actions"] = ["no-op"]
            resource["change"]["after"]["id"] = resource["address"].replace("module.network.", "id-")
            resource["change"]["before"] = copy.deepcopy(resource["change"]["after"])
            resource["change"]["after_unknown"].pop("id", None)
        for resource in plan["resource_changes"]:
            if resource["address"].startswith("module.network.aws_route.private_app_internet"):
                index = int(resource["address"][-2])
                table = next(item for item in plan["resource_changes"] if item["address"] == f"module.network.aws_route_table.private_app[{index}]")
                resource["change"]["after"]["route_table_id"] = table["change"]["after"]["id"]
                resource["change"]["after_unknown"].pop("route_table_id", None)
            elif resource["address"] == "module.network.aws_route.public_internet":
                table = next(item for item in plan["resource_changes"] if item["address"] == "module.network.aws_route_table.public")
                resource["change"]["after"]["route_table_id"] = table["change"]["after"]["id"]
                resource["change"]["after_unknown"].pop("route_table_id", None)
        self.check(plan)
        altered = copy.deepcopy(plan)
        altered["resource_changes"][-1]["change"]["after"]["gateway_id"] = "igw-foreign"
        with self.assertRaises(ValueError): self.check(altered)
        changed = copy.deepcopy(plan)
        route = next(item for item in changed["resource_changes"] if item["address"] == "module.network.aws_route.private_app_internet[0]")
        route["change"]["after"]["route_table_id"] = "rtb-foreign"
        with self.assertRaises(ValueError): self.check(changed)

    def test_reject_wrong_links_unknown_or_foreign_parents(self):
        for case in ("missing", "wrong-index", "foreign-owner", "wrong-vpc", "wrong-gateway", "unknown", "db-route"):
            plan = fixture()
            resources = plan["resource_changes"]
            if case == "missing": resources.pop(2)
            elif case == "wrong-index": resources[-1]["address"] = "module.network.aws_route_table_association.public[1]"
            elif case == "foreign-owner": resources[1]["change"]["after"]["tags_all"]["Owner"] = "foreign"
            elif case == "wrong-vpc": resources[2]["change"]["after"]["vpc_id"] = "vpc-other"
            elif case == "wrong-gateway": resources[4]["change"]["after"]["gateway_id"] = "igw-other"
            elif case == "unknown": resources[4]["change"]["after_unknown"]["gateway_id"] = True
            else: resources[4]["address"] = "module.network.aws_route.private_db_internet[0]"
            with self.subTest(case=case), self.assertRaises(ValueError): self.check(plan)

    def test_destruction_is_address_commit_and_digest_bound(self):
        plan = fixture()
        for resource in plan["resource_changes"]:
            resource["change"].update(actions=["delete"], before=copy.deepcopy(resource["change"]["after"]), after=None)
        addresses = [r["address"] for r in plan["resource_changes"]]
        for approval in (None, {"environment": "test", "commit": "c" * 40, "sha256": DIGEST, "addresses": addresses}, {"environment": "test", "commit": COMMIT, "sha256": "d" * 64, "addresses": addresses}):
            with self.assertRaises(ValueError): self.check(plan, approval)
        self.check(plan, {"environment": "test", "commit": COMMIT, "sha256": DIGEST, "addresses": addresses})
