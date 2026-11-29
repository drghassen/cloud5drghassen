# Controlled TEST destruction

Only TEST supports `environment=test-destroy`. A plan-only dispatch is safe
with `apply=false`. Keep `TERRAFORM_TEST_DESTROY_ENABLED` unset or false until
an explicit maintenance decision. Existing TEST deployment, private S3 saved
plan handoff, OIDC roles, concurrency group and environment reviewers are reused.

A destruction apply requires a new dispatch with `apply=true`, the TEST S3
handoff flag, the destroy enable flag, the exact plan digest, commit and complete
set of deletion addresses in `TERRAFORM_DESTRUCTION_APPROVAL`, and the TEST
environment approval. Review the actual run's saved plan privately before
setting the approval and releasing the waiting job. A plan-only run cannot
be applied by another run. Never generate the approval automatically.

TEST RDS deletion skips the final snapshot. Confirm data disposal or backups
and check that the application bucket is empty, including object versions and
delete markers. Keep `force_destroy=false`. Do not destroy bootstrap state,
OIDC roles or DEV/PROD. Do not run overlapping mutations. After completion,
verify the Terraform state is empty and separately inventory AWS for orphaned
or billable resources. State emptiness is not proof of their absence. Disable
the destroy flag and remove the one-time approval after the run. A failed
apply requires reconciliation, not an automatic retry.

## Opt-in lifecycle after deployment

`environment=test`, `apply=true`, `auto_destroy=true` and repository variable
`TERRAFORM_TEST_DESTROY_ENABLED=true` opt into a cleanup plan only after the
post-deployment validation job succeeds. The TEST S3 handoff flag must also
be enabled. Defaults do not destroy. Validation failure or cancellation
prevents cleanup. The cleanup plan and diagnostics use a separate `/cleanup/`
namespace in the same run; deployment evidence is not overwritten.

The TEST environment reviewer approves the cleanup job separately in GitHub
Actions (Review deployments, test, Approve and deploy). Review that run's
cleanup summary and privately inspect the versioned plan if needed. No manual
JSON variable is required for this lifecycle mode. The protected `test`
environment with required reviewers and a main-only branch policy is a mandatory
external prerequisite; the Python helper does not independently attest a review.
The workflow verifies the same-run versioned plan and digest, exact reviewed
57-address TEST topology, and existing ownership rules. A changed topology
requires a policy review. The first deployment approval is not a cleanup
approval. The internal policy envelope is not an independent human approval.
The standalone `test-destroy` mode retains its original exact manual JSON
approval requirement. Turn off the destroy flag when finished.

The TEST workflow-level lifecycle lock serializes TEST dispatches using this
workflow; direct operator mutations outside GitHub must also be prohibited
while the lifecycle is active. GitHub concurrency may replace pending runs.
The job-level state lock is retained. Check the account, empty application
bucket (including versions and delete markers), and authorized data disposal
before approval. Post-cleanup state verification does not prove AWS has no
orphan resources; inventory AWS separately. A failed or cancelled cleanup
requires reconciliation; never automatically retry a partially applied plan.

## Two-phase post-validation cleanup

The environment approval authorizes the reviewed complete deletion scope,
not the execution bytes of the later two phase plans. The original saved plan
is verified again. Phase 1 targets the reviewed resources other than the NAT
EIP and refuses any changed resource attributes or unexpected actions. Phase 2
requires the EIP to be the sole remaining managed resource, creates a refreshed
plan, and verifies the same allocation, tags and absence of association. Both
phase plans must pass the ownership gate and their own SHA256 checks before
apply. Any failure stops the job and requires reconciliation. All phase command
output goes to private diagnostics. No IAM broadening and no automatic retry.
Terraform targeting is an exceptional workaround for the provider's stale
EIP association behavior; scope mismatch must fail closed. The independent
test-destroy mode is unchanged.
