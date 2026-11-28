# TEST alerts KMS bootstrap

This independent Terraform root manages exactly one symmetric, single-region
customer-managed key and its `alias/cloud5-infra-test-alerts` alias. It has its
own local state and no dependency on the TEST workload state. Destroying a TEST
workload must not include this root. The key has a 30-day deletion window and
Terraform `prevent_destroy`; removing the resource block also removes that
configuration-level protection, and it does not prevent out-of-band deletion.

The key policy follows the DEV model: account-root delegation enables the
account to grant KMS permissions through IAM, while CloudWatch is limited to the
four named TEST alarms and SNS to the exact TEST topic encryption context.
In a shared account, the root statement is **account delegation**, not a grant
solely to the root user: appropriately authorized IAM principals in the account
may be granted KMS permissions. Review IAM and grants separately. The service
statements do not grant cryptographic permissions to GitHub OIDC roles.

## Operator preflight and collision review

Use approved operator credentials for account `326553917564` and `eu-west-1`.
The operator needs KMS metadata access and permissions appropriate to any later
approved deployment. The commands below are read-only, apart from local init,
tests and plan creation. No apply is included.

```powershell
aws sts get-caller-identity
aws kms list-aliases --region eu-west-1 --query "Aliases[?AliasName=='alias/cloud5-infra-test-alerts']"
aws kms list-keys --region eu-west-1
```

Absence of the alias does **not** prove absence of a related key: inventory keys
without aliases as well. With appropriate authorization inspect account-owned
customer-managed key descriptions, tags, aliases, state and policies using
`describe-key`, `list-resource-tags`, `list-aliases --key-id` and
`get-key-policy`. Compare with the existing asset inventory and ownership
records; stop on a potential duplicate, incomplete pagination, or access denied.
Do not alter or claim keys belonging to another owner. `ListKeys` can include
shared keys, so confirm ownership before inspecting a key in detail.

## Local validation and saved plan

```powershell
terraform -chdir=bootstrap/kms-test-alerts init -backend=false -input=false -lockfile=readonly
terraform -chdir=bootstrap/kms-test-alerts validate
terraform -chdir=bootstrap/kms-test-alerts test
$private = Join-Path $env:USERPROFILE 'cloud5-private-kms-test-review'
New-Item -ItemType Directory -Force -Path $private | Out-Null
terraform -chdir=bootstrap/kms-test-alerts plan -input=false -out="$private/kms-test.tfplan"
terraform -chdir=bootstrap/kms-test-alerts show -no-color "$private/kms-test.tfplan"
Get-FileHash "$private/kms-test.tfplan" -Algorithm SHA256
```

Review a plan showing exactly one new key and one new alias, no changes or
deletions, the TEST-only policy and tags, the correct account and region, and
the independent local state. A mock test proves configuration properties, not
effective AWS authorization; the Python contract test checks the lifecycle
declaration structurally, not as a runtime resource attribute. Store plans and
state privately, never commit them, and proceed only under the operator's
separate deployment approval. Verify the saved plan hash again before any apply.

After an approved deployment, retrieve the outputs with `terraform
-chdir=bootstrap/kms-test-alerts output` and check `describe-key`,
`get-key-rotation-status`, `get-key-policy`, `list-resource-tags` and
`list-aliases --key-id` for that exact key. Verify account, region, alias,
rotation period, tags, policy and key state. Back up
`bootstrap/kms-test-alerts/terraform.tfstate` securely outside the repository,
restrict access, and retain recovery copies after every state change. Do not
overwrite an existing state with a backup without a separately reviewed recovery.

The key incurs recurring charges even when TEST workloads are absent; KMS API
requests and retained rotated key material can also incur charges. Check the
current [AWS KMS pricing](https://aws.amazon.com/kms/pricing/) for the region.
Disabling or scheduling deletion can interrupt SNS delivery and decryptions;
after the deletion window, deleted key material cannot be recovered. Rotation
does not remove the need for the key or its state backup.
