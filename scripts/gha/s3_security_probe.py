#!/usr/bin/env python3
"""Run tightly scoped synthetic S3 authorization probes using the AWS CLI."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ACCOUNT = "326553917564"
BUCKET = "cloud5-terraform-drghassen-state-326553917564"
ROLES = {"plan-create": "test-plan", "test-apply": "test-apply", "dev-apply": "dev-apply", "plan-check": "test-plan"}
BODY = b"Cloud5 synthetic S3 security probe\n"


def classify(returncode, stderr, expected):
    if returncode == 0:
        return ("ALLOW", "-", "PASS" if expected == "ALLOW" else "FAIL")
    match = re.search(r"An error occurred \(([A-Za-z0-9]+)\) when calling the [A-Za-z0-9]+ operation:", stderr)
    code = match.group(1) if match else "UnknownError"
    if code in {"AccessDenied", "AccessDeniedException"}:
        return ("DENY", code, "PASS" if expected == "DENY" else "FAIL")
    # Never echo an arbitrary token parsed from private AWS diagnostics.
    known_errors = {'NoSuchKey', 'NoSuchVersion', 'NoSuchBucket', 'ExpiredToken', 'InvalidToken',
                    'InvalidAccessKeyId', 'SignatureDoesNotMatch', 'RequestTimeout',
                    'InvalidRequest', 'InternalError', 'SlowDown'}
    return ("ERROR", code if code in known_errors else "UnknownError", "ERROR")


def aws(*args):
    try:
        return subprocess.run(["aws", *args, "--region", "eu-west-1", "--no-cli-pager"], text=True, capture_output=True, timeout=45, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return subprocess.CompletedProcess(args, 1, "", "")


def valid_version(value):
    return bool(value and value not in {"None", "null"} and re.fullmatch(r"[A-Za-z0-9._+\-/=]{1,1024}", value))


def main():
    stage = sys.argv[1]
    role = ROLES[stage]
    run = os.environ["GITHUB_RUN_ID"]
    attempt = os.environ["GITHUB_RUN_ATTEMPT"]
    if not re.fullmatch(r"[1-9][0-9]*", run) or attempt != "1":
        raise ValueError("Invalid run identifiers")
    session = f"cloud5-s3-{run}-{attempt}"
    if len(session) > 64:
        raise ValueError("Session name exceeds STS limit")
    ident = aws("sts", "get-caller-identity", "--output", "json")
    try:
        identity = json.loads(ident.stdout)
        expected_arn = f"arn:aws:sts::{ACCOUNT}:assumed-role/cloud5-infra-{role.split('-')[0]}-github-terraform-{role.split('-')[1]}/{session}"
        if ident.returncode != 0 or identity.get("Account") != ACCOUNT or identity.get("Arn") != expected_arn:
            raise ValueError("Unexpected STS identity")
    except (ValueError, AttributeError):
        print("Identity verification failed", file=sys.stderr)
        return 1
    plan = f"cloud5/ci-plans/v1/test/security-probe/{run}/{attempt}/synthetic"
    diag = f"cloud5/ci-diagnostics/v1/test/security-probe/{run}/{attempt}/synthetic"
    dev = f"cloud5/ci-diagnostics/v1/dev/security-probe/{run}/{attempt}/cross-env"
    cross = f"cloud5/ci-diagnostics/v1/test/security-probe/{run}/{attempt}/cross-env"
    records = []
    with tempfile.TemporaryDirectory(prefix="cloud5-s3-probe-") as temp:
        source = Path(temp) / "synthetic"
        source.write_bytes(BODY)
        download = str(Path(temp) / "download")

        def probe(test_id, operation, expected, *params):
            result = aws("s3api", operation, "--bucket", BUCKET, *params, "--expected-bucket-owner", ACCOUNT, "--output", "json")
            observed, code, status = classify(result.returncode, result.stderr, expected)
            records.append([test_id, role, operation, expected, observed, code, status])
            if result.returncode == 0 and operation in {"put-object", "delete-object"}:
                try:
                    version = json.loads(result.stdout).get("VersionId", "")
                    if not valid_version(version):
                        raise ValueError("missing version")
                    key = params[params.index("--key") + 1]
                    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
                        summary.write(f"Successful {operation}: `{key}` version `{version}`\n\n")
                except (ValueError, IndexError, KeyError):
                    records.append([test_id + "-version", role, operation, "VERSION", "ERROR", "InvalidVersion", "ERROR"])
            return result, status

        def output(name, value):
            if not valid_version(value):
                raise ValueError("Missing or invalid S3 version")
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
                out.write(f"{name}={value}\n")

        def put(test_id, key, expected, encryption="AES256"):
            flags = ["--key", key, "--body", str(source), "--if-none-match", "*"]
            if encryption:
                flags += ["--server-side-encryption", encryption]
            return probe(test_id, "put-object", expected, *flags)

        def blocked(*test_ids):
            for test_id in test_ids:
                records.append([test_id, role, "prerequisite", "EXECUTED", "BLOCKED", "PrerequisiteFailed", "ERROR"])

        if stage == "plan-create":
            result, status = put("P01", plan, "ALLOW")
            if status == "PASS":
                try:
                    plan_version = json.loads(result.stdout)["VersionId"]
                    output("plan_version", plan_version)
                    probe("P02-version", "get-object", "DENY", "--key", plan, "--version-id", plan_version, download)
                    probe("P02", "get-object", "DENY", "--key", plan, download)
                except (ValueError, KeyError):
                    records.append(["P01-version", role, "put-object", "VERSION", "ERROR", "InvalidVersion", "ERROR"])
                    blocked("P02", "P02-version")
            else:
                blocked("P02", "P02-version")
        elif stage == "test-apply":
            version = os.environ.get("PLAN_VERSION", "")
            if not valid_version(version):
                raise ValueError("Invalid plan version")
            result, status = probe("A01", "get-object", "ALLOW", "--key", plan, "--version-id", version, download)
            if status == "PASS":
                matches = hashlib.sha256(Path(download).read_bytes()).digest() == hashlib.sha256(BODY).digest()
                records.append(["A01-sha256", role, "sha256", "MATCH", "MATCH" if matches else "MISMATCH", "-", "PASS" if matches else "FAIL"])
            else:
                blocked("A01-sha256")
            result, status = put("A02", diag, "ALLOW")
            diag_version = ""
            if status == "PASS":
                try:
                    diag_version = json.loads(result.stdout)["VersionId"]
                    output("diag_version", diag_version)
                except (ValueError, KeyError):
                    records.append(["A02-version", role, "put-object", "VERSION", "ERROR", "InvalidVersion", "ERROR"])
            put("A03", diag + "-no-sse", "DENY", None)
            put("A03-kms", diag + "-kms", "DENY", "aws:kms")
            if valid_version(diag_version):
                probe("A04", "get-object", "DENY", "--key", diag, download)
                probe("A05", "get-object", "DENY", "--key", diag, "--version-id", diag_version, download)
                probe("A06", "delete-object", "DENY", "--key", diag, "--version-id", diag_version)
                probe("A07", "delete-object", "DENY", "--key", diag)
            else:
                blocked("A04", "A05", "A06", "A07")
            put("A08", dev, "DENY")
            put("A09", plan + "-apply", "DENY")
        elif stage == "dev-apply":
            put("D01", cross, "DENY")
        else:
            version = os.environ.get("DIAG_VERSION", "")
            if not valid_version(version):
                raise ValueError("Invalid diagnostics version")
            probe("P03", "get-object", "DENY", "--key", diag, download)
            probe("P04", "get-object", "DENY", "--key", diag, "--version-id", version, download)

        for env in ("dev", "test", "prod"):
            result = aws("s3api", "list-objects-v2", "--bucket", BUCKET, "--prefix", f"cloud5/ci-diagnostics/v1/{env}/security-probe/{run}/{attempt}/", "--no-paginate", "--max-keys", "1", "--expected-bucket-owner", ACCOUNT, "--output", "json")
            observed, code, status = classify(result.returncode, result.stderr, "DENY")
            records.append([f"L-{env}", role, "list-objects-v2", "DENY", observed, code, status])

    lines = ["| Test | Role | Operation | Expected | Observed | AWS code | Status |", "| --- | --- | --- | --- | --- | --- | --- |"]
    lines += ["| " + " | ".join(row) + " |" for row in records]
    report = "\n".join(lines) + "\n"
    print('::group::S3 authorization probe results')
    for row in records:
        status = 'BLOCKED' if row[4] == 'BLOCKED' else 'FAIL' if row[-1] == 'ERROR' else row[-1]
        print(f'[{status}] {row[0]} {row[2]}: {status}')
    print(report)
    print('::endgroup::')
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
        summary.write(report)
    return int(any(row[-1] != "PASS" for row in records))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyError, ValueError, IndexError, OSError):
        print("Probe setup or evidence validation failed", file=sys.stderr)
        sys.exit(1)
