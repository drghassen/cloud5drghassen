#!/usr/bin/env bash
set -euo pipefail
umask 077

: "${RUNNER_TEMP:?}" "${GITHUB_RUN_ID:?}" "${GITHUB_RUN_ATTEMPT:?}" "${STATE_BUCKET:?}"
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
test "$STATE_BUCKET" = 'cloud5-terraform-drghassen-state-326553917564'
[[ "$GITHUB_RUN_ID" =~ ^[1-9][0-9]*$ ]]
test "$GITHUB_RUN_ATTEMPT" = '1'
private_dir="$RUNNER_TEMP/cloud5-test-diagnostics-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
prefix="cloud5/ci-diagnostics/v1/test/$GITHUB_RUN_ID/$GITHUB_RUN_ATTEMPT"
case "${TEST_DIAGNOSTIC_PHASE:-deploy}" in
  deploy) ;;
  cleanup) prefix="$prefix/cleanup"; private_dir="$private_dir-cleanup" ;;
  *) exit 1 ;;
esac
operation="${1:?operation required}"
shift

upload() {
  local kind="$1" version
  if ! version="$(aws s3api put-object --bucket "$STATE_BUCKET" --key "$prefix/$kind.log" \
    --body "$private_dir/$kind.log" --server-side-encryption AES256 --if-none-match '*' \
    --expected-bucket-owner 326553917564 --query VersionId --output text \
    2>"$private_dir/$kind-upload.err")"; then return 1; fi
  [[ -n "$version" && "$version" != None && "$version" != null && "$version" =~ ^[A-Za-z0-9._+=/-]+$ && ${#version} -le 1024 ]] || return 1
  printf 'Private diagnostic: %s; version: %s\n' "$prefix/$kind.log" "$version"
}

run_private() {
  local kind="$1"
  shift
  python3 "$script_dir/private_command.py" test "$kind" "$private_dir/$kind.log" -- "$@"
}

case "$operation" in
  preflight)
    test "$#" -eq 0
    mkdir -m 700 "$private_dir"
    printf 'diagnostics preflight\n' > "$private_dir/preflight.log"
    if ! upload preflight; then
      echo '::error::Private TEST diagnostics preflight failed; Apply was not started.' >&2
      exit 1
    fi
    ;;
  gate|apply)
    test "$#" -gt 0
    test -d "$private_dir"
    command_status=0
    run_private "$operation" "$@" || command_status=$?
    upload_status=0
    upload "$operation" || upload_status=$?
    if [[ "$operation" == apply ]] && (( command_status != 0 || upload_status != 0 )); then
      echo '::error::TEST Apply or its diagnostic upload failed; reconcile AWS and Terraform state manually before any retry.' >&2
    elif (( command_status != 0 || upload_status != 0 )); then
      echo '::error::TEST ownership gate or diagnostic upload failed; Apply was not started.' >&2
    fi
    (( command_status == 0 && upload_status == 0 )) || exit 1
    ;;
  *) exit 1 ;;
esac
