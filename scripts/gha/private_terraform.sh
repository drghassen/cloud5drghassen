#!/usr/bin/env bash
# Run a Terraform operation without publishing its raw output.
set -euo pipefail
umask 077

: "${RUNNER_TEMP:?}"
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
environment="${1:?environment required}"
operation="${2:?operation required}"
shift 2

case "$environment" in dev|test|prod) ;; *) exit 2 ;; esac
case "$operation" in plan|ownership|apply) ;; *) exit 2 ;; esac
test "$#" -gt 0

log="$RUNNER_TEMP/terraform-$environment-$operation.log"
exec python3 "$script_dir/private_command.py" "$environment" "$operation" "$log" -- "$@"
