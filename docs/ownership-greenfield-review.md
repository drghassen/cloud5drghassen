# Greenfield ownership gate: remaining review

The historical TEST plan from run `46198624167` is evidence for offline
regression only. It is not deployable under a different commit. Its 57 managed
creations include an SSM attachment whose role and policy can be checked, nine
network routes/associations whose parent IDs are unknown, and six storage
children with unknown parent bucket or security fields. The other 41 creations
pass the pre-existing ownership checks when evaluated together.

The gate verifies the attachment and supports the nine TEST greenfield network
links through an explicit contract: it verifies the pinned source hashes,
module configuration references, count expressions, TEST NAT count, exact
parent addresses, creation actions and ownership. The source hashes bind the
index expressions and NAT conditional; references alone are insufficient. A
source change requires explicit contract review. Existing resources and
destructions still require matching known IDs and, for deletion, approval.

The storage module now computes bucket names and policy ARNs before Apply,
with explicit dependencies on the bucket. The historical plan still fails on
its six old storage children because its policy and bucket values were unknown.
Versioning's `status` was known; the provider-computed `mfa_delete` was not.
The gate verifies the status explicitly without accepting an unknown status.

Before deployment, verify the complete new plan, including storage lifecycle
provider-computed fields and known ownership tags. Mocked provider output has
unknown `tags_all` and lifecycle fields, so it is not evidence that the real
gate passes. Review a fresh saved plan tied to the new commit; confirm that DEV
has no effective bucket changes or replacement. Do not apply the historical plan.

## Operator validation of the final commit

The following are plan-only commands. Use the approved account, access-controlled
private storage and the same variables as the workflow. Locking and refresh are
enabled. If an identity, init, plan, hash, or gate check fails, stop; do not
interpret the existence of a saved file as approval. Plans and rendered JSON
can contain secrets and must not be committed or published.

```powershell
$reviewDir = Join-Path $env:LOCALAPPDATA ('Cloud5\plans\greenfield-review-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $reviewDir | Out-Null
aws sts get-caller-identity
git status --short --branch
$commit = (git rev-parse HEAD).Trim()
terraform -chdir=environments/dev init -reconfigure -input=false -lockfile=readonly -backend-config='bucket=cloud5-terraform-drghassen-state-326553917564' -backend-config='region=eu-west-1'
terraform -chdir=environments/dev plan -input=false -detailed-exitcode -var-file=terraform.tfvars.example "-out=$reviewDir/dev.tfplan"
terraform -chdir=environments/dev show -no-color "$reviewDir/dev.tfplan"
Get-FileHash "$reviewDir/dev.tfplan" -Algorithm SHA256
```

DEV acceptance requires exit code 0 and no create, update, delete or replace.
Inspect drift separately even when a plan shows no proposed resource actions.
The local plan must be generated from a clean checkout of the final corrective
commit; the hash of a dirty working tree does not identify its changes.

Only after DEV review, generate a new TEST saved plan from that same clean
commit, using operator plan/read credentials. The gate's main entry point also
verifies that `GITHUB_SHA` matches the checked-out commit:

```powershell
terraform -chdir=environments/test init -reconfigure -input=false -lockfile=readonly -backend-config='bucket=cloud5-terraform-drghassen-state-326553917564' -backend-config='region=eu-west-1'
terraform -chdir=environments/test plan -input=false -detailed-exitcode -var-file=terraform.tfvars.example "-out=$reviewDir/test.tfplan"
terraform -chdir=environments/test show -no-color "$reviewDir/test.tfplan"
Get-FileHash "$reviewDir/test.tfplan" -Algorithm SHA256
$env:GITHUB_SHA = $commit
python scripts/gha/check_plan_ownership.py --environment test --plan "$reviewDir/test.tfplan"
```

`terraform plan -detailed-exitcode` returns 2 when changes are proposed; review
those actions privately and require an explicit successful ownership gate before
any deployment approval. The gate checks commit, digest, approval, unknown
values and every managed resource. This plan is not authorization to apply it.
