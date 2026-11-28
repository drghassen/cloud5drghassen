mock_provider "aws" {
  override_during = plan
  mock_resource "aws_kms_key" {
    defaults = { key_id = "12345678-1234-1234-1234-123456789012" }
  }
}

run "test_alerts_key_security" {
  command = plan

  assert {
    condition = (
      aws_kms_key.alerts.customer_master_key_spec == "SYMMETRIC_DEFAULT" &&
      aws_kms_key.alerts.key_usage == "ENCRYPT_DECRYPT" &&
      aws_kms_key.alerts.enable_key_rotation && aws_kms_key.alerts.rotation_period_in_days == 365 &&
      aws_kms_key.alerts.deletion_window_in_days == 30 && !aws_kms_key.alerts.multi_region &&
      !aws_kms_key.alerts.bypass_policy_lockout_safety_check &&
      aws_kms_alias.alerts.name == "alias/cloud5-infra-test-alerts" &&
      aws_kms_alias.alerts.target_key_id == aws_kms_key.alerts.key_id &&
      aws_kms_key.alerts.tags == tomap({ Owner = "drghassen", Project = "terraform-cloud-project", Environment = "test", ManagedBy = "Terraform", Name = "cloud5-infra-test-alerts" })
    )
    error_message = "TEST key configuration, alias association, and tags must match the approved contract."
  }

  assert {
    condition = (
      length(jsondecode(aws_kms_key.alerts.policy).Statement) == 3 &&
      one([for s in jsondecode(aws_kms_key.alerts.policy).Statement : s if s.Sid == "EnableAccountIAMPermissions"]) == {
        Sid = "EnableAccountIAMPermissions", Effect = "Allow", Principal = { AWS = "arn:aws:iam::326553917564:root" }, Action = "kms:*", Resource = "*"
      } &&
      one([for s in jsondecode(aws_kms_key.alerts.policy).Statement : s if s.Sid == "AllowProjectCloudWatchAlarms"]).Principal.Service == "cloudwatch.amazonaws.com" &&
      length(keys(one([for s in jsondecode(aws_kms_key.alerts.policy).Statement : s if s.Sid == "AllowProjectCloudWatchAlarms"]).Principal)) == 1 &&
      length(keys(one([for s in jsondecode(aws_kms_key.alerts.policy).Statement : s if s.Sid == "AllowProjectCloudWatchAlarms"]).Condition)) == 2 &&
      length(keys(one([for s in jsondecode(aws_kms_key.alerts.policy).Statement : s if s.Sid == "AllowProjectCloudWatchAlarms"]).Condition.StringEquals)) == 1 &&
      length(keys(one([for s in jsondecode(aws_kms_key.alerts.policy).Statement : s if s.Sid == "AllowProjectCloudWatchAlarms"]).Condition.ArnEquals)) == 1 &&
      toset(one([for s in jsondecode(aws_kms_key.alerts.policy).Statement : s if s.Sid == "AllowProjectCloudWatchAlarms"]).Action) == toset(["kms:GenerateDataKey*", "kms:Decrypt"]) &&
      one([for s in jsondecode(aws_kms_key.alerts.policy).Statement : s if s.Sid == "AllowProjectCloudWatchAlarms"]).Condition.StringEquals["aws:SourceAccount"] == "326553917564" &&
      toset(one([for s in jsondecode(aws_kms_key.alerts.policy).Statement : s if s.Sid == "AllowProjectCloudWatchAlarms"]).Condition.ArnEquals["aws:SourceArn"]) == toset([for name in ["alb-5xx-high", "ec2-cpu-high", "healthy-hosts-low", "rds-storage-low"] : "arn:aws:cloudwatch:eu-west-1:326553917564:alarm:cloud5-infra-test-${name}"]) &&
      one([for s in jsondecode(aws_kms_key.alerts.policy).Statement : s if s.Sid == "AllowProjectSNSEncryption"]).Principal.Service == "sns.amazonaws.com" &&
      length(keys(one([for s in jsondecode(aws_kms_key.alerts.policy).Statement : s if s.Sid == "AllowProjectSNSEncryption"]).Principal)) == 1 &&
      length(keys(one([for s in jsondecode(aws_kms_key.alerts.policy).Statement : s if s.Sid == "AllowProjectSNSEncryption"]).Condition)) == 1 &&
      length(keys(one([for s in jsondecode(aws_kms_key.alerts.policy).Statement : s if s.Sid == "AllowProjectSNSEncryption"]).Condition.StringEquals)) == 1 &&
      toset(one([for s in jsondecode(aws_kms_key.alerts.policy).Statement : s if s.Sid == "AllowProjectSNSEncryption"]).Action) == toset(["kms:GenerateDataKey", "kms:Decrypt"]) &&
      one([for s in jsondecode(aws_kms_key.alerts.policy).Statement : s if s.Sid == "AllowProjectSNSEncryption"]).Condition.StringEquals["kms:EncryptionContext:aws:sns:topicArn"] == "arn:aws:sns:eu-west-1:326553917564:cloud5-infra-test-alerts" &&
      alltrue([for s in jsondecode(aws_kms_key.alerts.policy).Statement : s.Effect == "Allow" && s.Resource == "*"]) &&
      !strcontains(aws_kms_key.alerts.policy, "cloud5-infra-dev") && !strcontains(aws_kms_key.alerts.policy, "cloud5-infra-prod")
    )
    error_message = "Key policy must retain the exact account delegation and TEST-only service access."
  }
}
