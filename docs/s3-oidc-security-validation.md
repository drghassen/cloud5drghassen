# S3 OIDC security validation

This manually dispatched, main-only workflow exercises actual OIDC sessions in
the existing `test-plan`, `test`, and `dev` environments, including their
approval rules. It runs independently of Terraform and does not deploy a
workload. It must first be reviewed and merged to main through normal review.

| Role | Synthetic operation | Expected |
| --- | --- | --- |
| TEST PLAN | AES256 PutObject plan; GetObject and GetObjectVersion plan | Allow; deny reads |
| TEST APPLY | GetObjectVersion plan and compare SHA-256 | Allow and match |
| TEST APPLY | AES256 PutObject diagnostics | Allow |
| TEST APPLY | PutObject without SSE or with aws:kms; diagnostics GetObject/GetObjectVersion and DeleteObject/DeleteObjectVersion | Deny |
| TEST APPLY | PutObject DEV diagnostics and TEST plan | Deny |
| DEV APPLY | PutObject TEST diagnostics | Deny |
| TEST PLAN | GetObject/GetObjectVersion TEST diagnostics | Deny |
| Each role | ListBucket on each diagnostic probe prefix | Deny |

Each request uses the approved bucket and expected owner. Keys are limited to
`cloud5/ci-plans/v1/test/security-probe/<run>/<attempt>/` or
`cloud5/ci-diagnostics/v1/{dev,test}/security-probe/<run>/<attempt>/`.
These paths fit the existing per-environment identity policies. No PROD writes
are attempted. ListBucket is tested separately with one key and no pagination;
unexpected authorization is a failure. Object-prefix denies alone do not prove
bucket-level isolation.
The report records only results, role names, AWS error codes and synthetic
object keys and version IDs. Only an explicit AWS AccessDenied is a valid deny;
other failures are errors. A failed prerequisite skips dependent jobs.
Reruns, including partial reruns, fail before AWS credentials are configured;
create a new `workflow_dispatch` run instead, to keep all object versions and
keys bound to the same run attempt.

The probes do create S3 objects. If an unexpected permission exists, a negative
PutObject can also create an object, and an unexpectedly successful delete can
create a delete marker or permanently remove the specified synthetic version.
Review the workflow summary even after failure or cancellation. Lifecycle may
expire objects independently. If the runner is interrupted between creation
and recording a version, an operator must inventory the exact run prefix.

For controlled execution after merge, using an authenticated GitHub CLI:

```powershell
gh workflow run s3-security-validation.yml --ref main
gh run list --workflow s3-security-validation.yml --limit 5
gh run view <RUN_ID>
```

After review, an operator with appropriate separate permissions can remove only
the exact synthetic keys and version IDs recorded in the summary. Verify the
account and bucket first; repeat the following individually for each recorded
version, including any delete marker. Never use recursive deletion:

```powershell
aws sts get-caller-identity
aws s3api delete-object --bucket cloud5-terraform-drghassen-state-326553917564 --expected-bucket-owner 326553917564 --key '<EXACT_SECURITY_PROBE_KEY>' --version-id '<EXACT_RECORDED_VERSION_ID>'
```

If a version ID was not recorded due to interruption, inspect only the exact
run/attempt prefix with `list-object-versions`, validate every key and version,
then delete individual confirmed synthetic versions. Do not grant deletion to
the CI roles. These probes test effective authorization at execution time and
do not prove permissions for other objects, sessions, or future configurations.
