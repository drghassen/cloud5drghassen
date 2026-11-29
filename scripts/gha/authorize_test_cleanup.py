"""Authorize only the GitHub-reviewed, same-run TEST cleanup plan.
The protected GitHub environment is the human authorization boundary.
The envelope below is a machine policy input, not a second human approval.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from check_test_destroy import destruction_addresses
from check_plan_ownership import validate_plan

# Reviewed TEST topology. Changes require a separate policy review.
EXPECTED = frozenset("""aws_vpc_security_group_egress_rule.web_to_database
module.compute.aws_autoscaling_group.web
module.compute.aws_autoscaling_policy.cpu_target
module.compute.aws_launch_template.web
module.database.aws_db_instance.this
module.database.aws_db_subnet_group.this
module.database.aws_security_group.database
module.database.aws_vpc_security_group_ingress_rule.from_web
module.load_balancer.aws_lb.this
module.load_balancer.aws_lb_listener.http
module.load_balancer.aws_lb_target_group.web
module.monitoring.aws_cloudwatch_dashboard.operations
module.monitoring.aws_cloudwatch_metric_alarm.this["alb-5xx-high"]
module.monitoring.aws_cloudwatch_metric_alarm.this["ec2-cpu-high"]
module.monitoring.aws_cloudwatch_metric_alarm.this["healthy-hosts-low"]
module.monitoring.aws_cloudwatch_metric_alarm.this["rds-storage-low"]
module.network.aws_default_security_group.this
module.network.aws_eip.nat[0]
module.network.aws_internet_gateway.this
module.network.aws_nat_gateway.this[0]
module.network.aws_route.private_app_internet[0]
module.network.aws_route.private_app_internet[1]
module.network.aws_route.public_internet
module.network.aws_route_table.private_app[0]
module.network.aws_route_table.private_app[1]
module.network.aws_route_table.private_db
module.network.aws_route_table.public
module.network.aws_route_table_association.private_app[0]
module.network.aws_route_table_association.private_app[1]
module.network.aws_route_table_association.private_db[0]
module.network.aws_route_table_association.private_db[1]
module.network.aws_route_table_association.public[0]
module.network.aws_route_table_association.public[1]
module.network.aws_subnet.private_app[0]
module.network.aws_subnet.private_app[1]
module.network.aws_subnet.private_db[0]
module.network.aws_subnet.private_db[1]
module.network.aws_subnet.public[0]
module.network.aws_subnet.public[1]
module.network.aws_vpc.this
module.notifications.aws_sns_topic.alerts
module.security.aws_iam_instance_profile.web_instance
module.security.aws_iam_role.web_instance
module.security.aws_iam_role_policy_attachment.systems_manager
module.security.aws_security_group.alb
module.security.aws_security_group.web
module.security.aws_vpc_security_group_egress_rule.alb_to_web
module.security.aws_vpc_security_group_egress_rule.web_https
module.security.aws_vpc_security_group_ingress_rule.alb_http
module.security.aws_vpc_security_group_ingress_rule.web_from_alb
module.storage.aws_s3_bucket.this
module.storage.aws_s3_bucket_lifecycle_configuration.this
module.storage.aws_s3_bucket_ownership_controls.this
module.storage.aws_s3_bucket_policy.this
module.storage.aws_s3_bucket_public_access_block.this
module.storage.aws_s3_bucket_server_side_encryption_configuration.this
module.storage.aws_s3_bucket_versioning.this""".splitlines())


def check_scope(plan):
    if destruction_addresses(plan) != EXPECTED:
        raise ValueError('unexpected TEST cleanup topology')


def check_reviewed_cleanup(plan, commit, digest, env):
    required = {
        'GITHUB_ACTIONS': 'true',
        'GITHUB_JOB': 'apply-test-cleanup',
        'GITHUB_EVENT_NAME': 'workflow_dispatch',
        'GITHUB_REF': 'refs/heads/main',
        'GITHUB_REPOSITORY': 'drghassen/cloud5drghassen',
        'GITHUB_RUN_ATTEMPT': '1',
        'DESTROY_ENABLED': 'true',
        'CLEANUP_ENVIRONMENT': 'test',
        'CLEANUP_APPLY': 'true',
        'CLEANUP_REQUESTED': 'true',
        'CLEANUP_VALIDATION_RESULT': 'success',
        'CLEANUP_PLAN_RESULT': 'success',
    }
    if any(env.get(k) != v for k, v in required.items()):
        raise ValueError('invalid cleanup job context')
    if (not re.fullmatch(r'[0-9a-f]{40}', commit) or
            commit != env.get('GITHUB_SHA') or commit != env.get('PLAN_COMMIT')):
        raise ValueError('cleanup commit mismatch')
    if not re.fullmatch(r'[0-9a-f]{64}', digest) or digest != env.get('PLAN_SHA'):
        raise ValueError('cleanup digest mismatch')
    run = env.get('GITHUB_RUN_ID', '')
    if not re.fullmatch(r'[1-9][0-9]*', run) or run != env.get('PLAN_RUN_ID'):
        raise ValueError('cleanup run mismatch')
    check_scope(plan)
    # Do not read or persist TERRAFORM_DESTRUCTION_APPROVAL in this mode.
    # The existing ownership gate still checks every resource and relationship.
    policy = {'environment': 'test', 'commit': commit, 'sha256': digest,
              'addresses': sorted(EXPECTED)}
    validate_plan(plan, 'test', commit, digest, policy)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--scope-only', action='store_true')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    try:
        path = args.plan.resolve(strict=True)
        if path != (root / 'environments/test/tfplan').resolve():
            raise ValueError('unexpected plan location')
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        plan = json.loads(subprocess.check_output([
            'terraform', f'-chdir={root / "environments/test"}',
            'show', '-json', str(path)], stderr=subprocess.PIPE))
        if args.scope_only:
            check_scope(plan)
        else:
            commit = subprocess.check_output(['git', '-C', str(root), 'rev-parse', 'HEAD'],
                                             text=True, stderr=subprocess.PIPE).strip()
            check_reviewed_cleanup(plan, commit, digest, os.environ)
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError('plan changed during verification')
    except (ValueError, TypeError, KeyError, AttributeError, OSError, subprocess.SubprocessError):
        print('[FAIL] TEST cleanup policy or ownership verification failed', file=sys.stderr)
        return 1
    print(f'[PASS] TEST cleanup matches the reviewed {len(EXPECTED)}-resource topology')
    if not args.scope_only:
        print('[PASS] Same-run plan integrity and TEST ownership verified')
    return 0


if __name__ == '__main__':
    sys.exit(main())
