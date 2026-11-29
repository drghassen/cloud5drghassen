# TEST validation role

Separate bootstrap state: `bootstrap/drghassen/test-validation/terraform.tfstate`.
Only a dedicated role and its inline read policy are managed here. Existing apply roles are untouched.

Before apply: create and protect GitHub environment `test-validation` for main only; verify repository OIDC subject format against the existing TEST role. Configure required reviewers according to the deployment policy. Review the exact plan and IAM Access Analyzer findings. Do not run a validation workflow until this role exists.

Read metadata only. EC2, ELBv2, Auto Scaling and CloudWatch metric statistics require wildcard resources; the region is constrained but their metadata may include other environments. RDS, S3, CloudWatch dashboards/alarms and SNS use exact named resource ARNs. No S3 objects or state access, secret retrieval, role passing, KMS decryption or mutation actions. STS GetCallerIdentity does not require an explicit permission.

Offline: `terraform init -backend=false -input=false`, `terraform validate`, `terraform test`. For actual bootstrap use the approved S3 backend bucket and a newly reviewed saved plan. Do not apply as part of this local patch validation.
