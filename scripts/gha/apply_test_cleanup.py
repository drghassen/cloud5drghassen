"""Execute the reviewed TEST cleanup scope in two exact, verified phases."""
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

from authorize_test_cleanup import EXPECTED, check_scope
from check_plan_ownership import validate_plan

EIP = 'module.network.aws_eip.nat[0]'
DATA = {'module.compute.data.aws_ami.amazon_linux', 'module.storage.data.aws_caller_identity.current'}
ROOT = Path(__file__).resolve().parents[2]
TF = ['terraform', f'-chdir={ROOT / "environments/test"}']


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def show(path):
    return json.loads(subprocess.check_output([*TF, 'show', '-json', str(path)]))


def deleted(plan, allowed_noop=frozenset()):
    rows = {}
    seen = set()
    for item in plan['resource_changes']:
        addr = item['address']
        change = item['change']
        if addr in seen or item.get('previous_address') is not None or change.get('importing') is not None:
            raise ValueError('duplicate, move or import in cleanup plan')
        seen.add(addr)
        if item['mode'] == 'data' and change['actions'] in (['read'], ['no-op']):
            continue
        if item['mode'] != 'managed':
            raise ValueError('unexpected resource mode')
        if addr in allowed_noop and change['actions'] == ['no-op']:
            continue
        if change['actions'] != ['delete'] or not isinstance(change.get('before'), dict) or change.get('after') is not None:
            raise ValueError('cleanup must be pure deletion')
        rows[addr] = (item['type'], change['before'])
    return rows


def check_phase(plan, original, phase):
    expected = set(EXPECTED) - {EIP} if phase == 1 else {EIP}
    rows = deleted(plan, {EIP} if phase == 1 else frozenset())
    if set(rows) != expected:
        raise ValueError('unexpected phase deletion scope')
    for addr, (kind, before) in rows.items():
        old_kind, old = original[addr]
        if kind != old_kind:
            raise ValueError('resource type changed')
        if phase == 1:
            if kind == 'aws_db_instance':
                # RDS advances this restore timestamp during normal backups.
                before = {k: v for k, v in before.items() if k != 'latest_restorable_time'}
                old = {k: v for k, v in old.items() if k != 'latest_restorable_time'}
            if before != old:
                raise ValueError('resource attributes changed since review')
        else:
            if kind != 'aws_eip' or not old.get('allocation_id') or any(before.get(k) != old.get(k) for k in ('id', 'allocation_id', 'arn', 'public_ip', 'tags', 'tags_all')):
                raise ValueError('residual EIP identity changed')
            if any(before.get(k) not in (None, '') for k in ('association_id', 'network_interface', 'instance', 'private_ip')):
                raise ValueError('residual EIP is still associated')
    return expected


def state_addresses():
    rows = subprocess.check_output([*TF, 'state', 'list'], text=True).splitlines()
    return set(rows) - DATA


def run_phase(path, original, phase, commit):
    args = [*TF, 'plan', '-destroy', '-refresh=true', '-input=false', '-var-file=terraform.tfvars.example', f'-out={path}']
    if phase == 1:
        args.extend(f'-target={a}' for a in sorted(EXPECTED - {EIP}))
    subprocess.run(args, check=True)
    sha = digest(path)
    plan = show(path)
    scope = check_phase(plan, original, phase)
    policy = {'environment': 'test', 'commit': commit, 'sha256': sha, 'addresses': sorted(scope)}
    validate_plan(plan, 'test', commit, sha, policy)
    if digest(path) != sha:
        raise ValueError('phase plan changed during validation')
    print(f'[PASS] Cleanup phase {phase}: {len(scope)} reviewed deletions; SHA256={sha}', flush=True)
    subprocess.run([*TF, 'apply', '-input=false', str(path)], check=True)


def main():
    if os.environ.get('GITHUB_JOB') != 'apply-test-cleanup' or os.environ.get('GITHUB_RUN_ATTEMPT') != '1':
        raise ValueError('unexpected cleanup job')
    commit = subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip()
    if commit != os.environ['GITHUB_SHA']:
        raise ValueError('commit mismatch')
    reviewed = ROOT / 'environments/test/tfplan'
    sha = digest(reviewed)
    if sha != os.environ['PLAN_SHA']:
        raise ValueError('reviewed plan digest mismatch')
    plan = show(reviewed)
    check_scope(plan)
    original = deleted(plan)
    validate_plan(plan, 'test', commit, sha, {'environment': 'test', 'commit': commit, 'sha256': sha, 'addresses': sorted(EXPECTED)})
    if digest(reviewed) != sha or state_addresses() != set(EXPECTED):
        raise ValueError('reviewed scope or state changed')
    with tempfile.TemporaryDirectory(prefix='cloud5-cleanup-', dir=os.environ['RUNNER_TEMP']) as tmp:
        run_phase(Path(tmp) / 'phase1.tfplan', original, 1, commit)
        if state_addresses() != {EIP}:
            raise ValueError('unexpected state after phase 1; reconcile manually')
        run_phase(Path(tmp) / 'phase2.tfplan', original, 2, commit)
        if state_addresses():
            raise ValueError('managed resources remain after phase 2')
    print('[PASS] Both TEST cleanup phases complete', flush=True)


if __name__ == '__main__':
    main()
