# Cloud5 — TEST post-deployment validation (v0.2)

## Scope
Standalone read-only checks for the TEST defaults on main after PR #17, with backup retention supplied explicitly (1 day). Python 3.10+ and AWS CLI v2 are required. No AWS credentials stored in the files. No Terraform state read, deployment, write API, or fault injection. HTTP is intentionally the demonstration endpoint, not production-grade HTTPS.

## Offline
From the repository root:

```powershell
python -m unittest discover -s scripts/gha -p "test_validate_test_deployment.py" -v
```

## Live (only after the TEST Apply has succeeded and after review of the script)
Use an approved TEST read-only identity. Check `aws sts get-caller-identity` locally; the script requires the exact dedicated assumed-role ARN and session `terraform-test-validation`. An IAM user or Apply role is rejected even in the expected account. Do not use the Apply role to run the checks. No secret retrieval is required. Generate a new report outside the repository:

```powershell
$report = Join-Path $env:LOCALAPPDATA "Cloud5\diagnostics\test-validation-$(Get-Date -Format yyyyMMdd-HHmmss).json"
python scripts/gha/validate_test_deployment.py --backup-days 1 --wait-seconds 600 --report $report
```

Review the exit code (0 pass, 1 fail), the report and the infrastructure status. The retry window is best effort: a final set of CLI calls can extend past it. Each CLI call and HTTP call has its own timeout. Failed or unready checks are retried, while passing checks are not repeated; this is a point-in-time smoke suite, not a continuous consistency guarantee.

## IAM / CI integration — IAM prepared, workflow pending
The dedicated TEST validation role IaC is in `bootstrap/github-terraform-test-validation`; deploy only after reviewing its plan and configuring GitHub environment `test-validation`. It has no state bucket access or write permissions. Enumerate the read APIs used by the script; use exact ARN scope where supported, region/account constraints and TEST scope where supported. Some Describe APIs need Resource `*`; document those exceptions. Configure trust for the actual GitHub environment and repository; validate the caller role as well as account for CI. Add a job depending on successful `apply-test`, with a bounded timeout and a protected, redacted report. Provide an independent, approved manual validation entry point so tests can be replayed without applying again. Review workflow/IAM changes together with the ongoing remediation. No automatic destroy on failure.

## Limits
This is an initial suite based on the current Terraform defaults, not a tested AWS integration. It checks the expected Nginx marker, ALB and targets, ASG/EC2, database configuration and network rules, S3 settings, CloudWatch recent datapoints and alarm configuration, SNS topic configuration, and topology/ownership of the resources it inspects. It does not prove SQL connectivity, object put/get, SNS delivery, actual failover, backup restoration, complete ownership of every resource, or continuous availability. CloudWatch's INSUFFICIENT_DATA is not treated as ALARM; fresh datapoints are checked separately. Actual notification delivery and resilience require separate, explicitly authorized tests. Update assertions for any approved configuration changes. Validate AWS responses and permissions on the live environment before adopting the suite as a required gate.
