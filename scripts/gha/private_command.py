#!/usr/bin/env python3
"""Run an allowlisted private CI operation with sanitized progress messages."""
import os
from pathlib import Path
import signal
import subprocess
import sys

ENVIRONMENTS = {'dev': 'DEV', 'test': 'TEST', 'prod': 'PROD'}
OPERATIONS = {'plan': 'plan', 'gate': 'ownership gate',
              'ownership': 'ownership gate', 'apply': 'apply'}


def main():
    if len(sys.argv) < 6 or sys.argv[4] != '--':
        return 2
    environment, operation = sys.argv[1:3]
    if environment not in ENVIRONMENTS or operation not in OPERATIONS:
        return 2
    runner_temp = Path(os.environ['RUNNER_TEMP']).resolve()
    log = Path(sys.argv[3]).resolve()
    if runner_temp not in log.parents:
        return 2
    label = f"Terraform {ENVIRONMENTS[environment]} {OPERATIONS[operation]}"
    print(f'::group::{label}', flush=True)
    print(f'[INFO] {label} started; detailed output remains private.', flush=True)
    process = None
    cancelled = None

    def forward(signum):
        if process is not None and process.poll() is None:
            try:
                if os.name == 'posix':
                    os.killpg(process.pid, signum)
                else:
                    process.terminate()
            except ProcessLookupError:
                # The child may have exited between poll and signal delivery.
                pass

    def stop(signum, _frame):
        nonlocal cancelled
        if cancelled is None:
            cancelled = signum
        forward(signum)

    previous = {sig: signal.signal(sig, stop) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        status = 1
        with log.open('wb') as private:
            if cancelled is None:
                process = subprocess.Popen(sys.argv[5:], stdout=private, stderr=subprocess.STDOUT,
                                           start_new_session=os.name == 'posix')
                if cancelled is not None:
                    forward(cancelled)
                while True:
                    try:
                        status = process.wait(timeout=30)
                        break
                    except subprocess.TimeoutExpired:
                        if cancelled is None:
                            print(f'[INFO] {label} is still running.', flush=True)
                        else:
                            print(f'[WARN] {label} is stopping after cancellation.', flush=True)
        if cancelled is not None:
            print(f'[CANCELLED] {label} interrupted.', file=sys.stderr, flush=True)
            return 128 + cancelled
        if status == 0:
            print(f'[PASS] {label} completed.', flush=True)
        else:
            print(f'[FAIL] {label} failed with exit code {status}.', file=sys.stderr, flush=True)
        return status if status >= 0 else 128 - status
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        print('::endgroup::', flush=True)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, KeyError, ValueError):
        print('[FAIL] Private operation could not start; details withheld.', file=sys.stderr)
        sys.exit(1)
