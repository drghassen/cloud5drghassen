# TEST validation CI integration

Create GitHub Environment `test-validation` before dispatch, restrict deployments to `main` and configure required reviewers according to the project policy (a second approval may be required after TEST Apply). Set environment variable `AWS_TERRAFORM_TEST_VALIDATION_ROLE_ARN` to the reviewed bootstrap output. The role must be deployed before dispatch. A manual validation uses `gh workflow run test-validation.yml --ref main`; do not rerun the previous Apply workflow. Fresh dispatch only.

The reusable workflow runs after successful `apply-test`, with a separate read-only OIDC session. Its job uses the same TEST concurrency group as Apply; do not schedule overlapping deployments or manual AWS modifications during validation. GitHub concurrency is not a distributed AWS lock and may replace a pending job. A failed validation marks the workflow failed, but does not roll back or destroy infrastructure.

The repository is public. Only an allowlisted evidence report (check IDs/statuses, environment, region, commit and run metadata) may be uploaded, for seven days. Raw runtime logs and reports stay on the ephemeral runner; no Terraform plan, state, AWS responses or credentials are uploaded. Failed preflight or runner errors may leave no evidence artifact. The report is a point-in-time configuration/health check, not proof of SQL traffic, SNS delivery, resilience or complete isolation. Manual validation is not evidence of a specific Apply unless correlated separately.

Keep the generated Terraform provider lock file under version control. Run local and CI tests for the new bootstrap. Never use the validation role to apply infrastructure.
