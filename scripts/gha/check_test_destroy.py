"""Check a pure TEST destroy plan and, before apply, exact digest-bound approval."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path


def destruction_addresses(plan):
    if not isinstance(plan, dict) or not isinstance(plan.get('resource_changes'), list):
        raise ValueError('resource changes missing')
    addresses = set()
    for item in plan['resource_changes']:
        mode = item.get('mode')
        change = item['change']
        if mode == 'data' and change['actions'] in (['read'], ['no-op']):
            continue
        address = item.get('address')
        if (mode != 'managed' or change['actions'] != ['delete'] or
                change.get('importing') is not None or item.get('previous_address') is not None or
                not isinstance(address, str) or not address or address in addresses):
            raise ValueError('plan is not pure managed destruction')
        addresses.add(address)
    if not addresses:
        raise ValueError('empty destruction scope')
    return addresses


def check_approval(approval, commit, digest, addresses):
    if not re.fullmatch(r'[0-9a-f]{40}', commit) or not re.fullmatch(r'[0-9a-f]{64}', digest):
        raise ValueError('invalid commit or digest')
    if not isinstance(approval, dict) or set(approval) != {'environment', 'commit', 'sha256', 'addresses'}:
        raise ValueError('approval missing or malformed')
    approved = approval['addresses']
    if (approval['environment'] != 'test' or approval['commit'] != commit or
            approval['sha256'] != digest or not isinstance(approved, list) or
            not all(isinstance(a, str) for a in approved) or
            len(approved) != len(addresses) or set(approved) != addresses):
        raise ValueError('approval does not exactly match TEST destruction')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan', required=True, type=Path)
    parser.add_argument('--require-approval', action='store_true')
    args = parser.parse_args()
    try:
        path = args.plan.resolve(strict=True)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        root = Path(__file__).resolve().parents[2]
        plan = json.loads(subprocess.check_output(['terraform', f'-chdir={root / "environments/test"}', 'show', '-json', str(path)], stderr=subprocess.PIPE))
        addresses = destruction_addresses(plan)
        if args.require_approval:
            commit = subprocess.check_output(['git', '-C', str(root), 'rev-parse', 'HEAD'], text=True, stderr=subprocess.PIPE).strip()
            if commit != os.environ.get('GITHUB_SHA'):
                raise ValueError('commit mismatch')
            check_approval(json.loads(os.environ.get('TERRAFORM_DESTRUCTION_APPROVAL', 'null')), commit, digest, addresses)
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError('plan changed during verification')
    except (ValueError, KeyError, TypeError, AttributeError, OSError, subprocess.SubprocessError):
        print('[FAIL] TEST destroy scope or approval verification failed', file=sys.stderr)
        return 1
    print(f'[PASS] TEST pure destruction scope: {len(addresses)} resources')
    if args.require_approval:
        print('[PASS] Exact digest-bound destruction approval verified')
    return 0


if __name__ == '__main__':
    sys.exit(main())
