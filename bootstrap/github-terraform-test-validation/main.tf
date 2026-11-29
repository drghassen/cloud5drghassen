provider "aws" {
  region              = "eu-west-1"
  allowed_account_ids = ["326553917564"]
}

locals {
  role_name = "cloud5-infra-test-github-terraform-validation"
  tags = {
    Owner       = "drghassen"
    Project     = "terraform-cloud-project"
    Environment = "test"
    ManagedBy   = "Terraform"
    Component   = "github-terraform-test-validation"
  }
}

resource "aws_iam_role" "validation" {
  name                 = local.role_name
  max_session_duration = 3600
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Federated = "arn:aws:iam::326553917564:oidc-provider/token.actions.githubusercontent.com" }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = {
        StringEquals = {
          "token.actions.githubusercontent.com:aud"                 = "sts.amazonaws.com"
          "token.actions.githubusercontent.com:sub"                 = "repo:drghassen@128297499/cloud5drghassen@1473229803:environment:test-validation"
          "token.actions.githubusercontent.com:ref"                 = "refs/heads/main"
          "token.actions.githubusercontent.com:repository_id"       = "1473229803"
          "token.actions.githubusercontent.com:repository_owner_id" = "128297499"
        }
      }
    }]
  })
  tags = merge(local.tags, { Name = local.role_name })
}

resource "aws_iam_role_policy" "validation" {
  name   = "${local.role_name}-read-only"
  role   = aws_iam_role.validation.name
  policy = file("${path.module}/policy.json")
}
