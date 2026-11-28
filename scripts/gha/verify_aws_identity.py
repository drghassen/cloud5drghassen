#!/usr/bin/env python3
"""Fail closed unless STS identifies the expected Cloud5 Terraform session."""
import json
import subprocess
import sys

ACCOUNT = "326553917564"


def valid_identity(identity, environment, role_type):
    if environment not in {"dev", "test", "prod"} or role_type not in {"plan", "apply"}:
        return False
    expected_arn = (
        f"arn:aws:sts::{ACCOUNT}:assumed-role/"
        f"cloud5-infra-{environment}-github-terraform-{role_type}/terraform-{environment}-{role_type}"
    )
    return isinstance(identity, dict) and identity.get("Account") == ACCOUNT and identity.get("Arn") == expected_arn


def main(args):
    if len(args) != 2 or args[0] not in {"dev", "test", "prod"} or args[1] not in {"plan", "apply"}:
        print("Invalid expected identity", file=sys.stderr)
        return 1
    try:
        result = subprocess.run(
            ["aws", "sts", "get-caller-identity", "--output", "json", "--no-cli-pager"],
            capture_output=True, text=True, check=True, timeout=30,
        )
        identity = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        print("Unable to verify AWS identity", file=sys.stderr)
        return 1
    if not valid_identity(identity, *args):
        print("Unexpected AWS identity", file=sys.stderr)
        return 1
    print("AWS account, role and session verified")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
