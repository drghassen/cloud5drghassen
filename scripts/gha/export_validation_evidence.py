"""Export allowlisted status-only evidence. Never publish raw AWS responses or logs."""
import json
import os
import re
import sys
from pathlib import Path

IDS = {f'T{i:02d}' for i in range(1, 13)}


def public_evidence(raw, commit, run_id, attempt):
    if not re.fullmatch(r'[0-9a-f]{40}', commit) or not re.fullmatch(r'[1-9][0-9]*', run_id) or attempt != '1':
        raise ValueError('invalid run metadata')
    if raw.get('environment') != 'test' or raw.get('region') != 'eu-west-1':
        raise ValueError('invalid environment')
    checks = raw['checks']
    rows = [{'id': item['id'], 'status': item['status']} for item in checks]
    found = {row['id'] for row in rows}
    if len(found) != len(rows) or any(row['status'] not in {'PASS', 'FAIL'} for row in rows):
        raise ValueError('invalid check results')
    if found == IDS:
        status = 'PASS' if all(row['status'] == 'PASS' for row in rows) else 'FAIL'
    elif rows == [{'id': 'PRE', 'status': 'FAIL'}]:
        status = 'FAIL'
    else:
        raise ValueError('incomplete validation results')
    if raw.get('status') != status:
        raise ValueError('inconsistent status')
    return {'environment': 'test', 'region': 'eu-west-1', 'commit': commit,
            'run_id': run_id, 'run_attempt': attempt, 'status': status,
            'checks': sorted(rows, key=lambda row: row['id'])}


def main():
    try:
        raw = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
        evidence = public_evidence(raw, os.environ['GITHUB_SHA'], os.environ['GITHUB_RUN_ID'], os.environ['GITHUB_RUN_ATTEMPT'])
        with Path(sys.argv[2]).open('x', encoding='utf-8') as report:
            json.dump(evidence, report, indent=2)
            report.write('\n')
        print(f"TEST validation: {evidence['status']}")
        return 0
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        print('Unable to produce sanitized validation evidence', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
