resource "aws_iam_policy" "prod_resource_lifecycle" {
  count = var.environment == "prod" ? 1 : 0

  name = "${local.role_name}-prod-resource-lifecycle"
  tags = var.common_tags
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "ManageProdASGMetrics"
        Effect   = "Allow"
        Action   = ["autoscaling:EnableMetricsCollection", "autoscaling:DisableMetricsCollection"]
        Resource = local.auto_scaling_group_arn
        Condition = {
          StringEquals = merge(
            { "aws:RequestedRegion" = var.aws_region },
            local.required_existing_tags
          )
        }
      },
      {
        Sid    = "CreateNatGatewayUsingOwnedProdResources"
        Effect = "Allow"
        Action = ["ec2:CreateNatGateway"]
        Resource = [
          "arn:aws:ec2:${var.aws_region}:${var.aws_account_id}:elastic-ip/*",
          "arn:aws:ec2:${var.aws_region}:${var.aws_account_id}:subnet/*",
          "arn:aws:ec2:${var.aws_region}:${var.aws_account_id}:vpc/*"
        ]
        Condition = {
          StringEquals = merge({ "aws:RequestedRegion" = var.aws_region }, local.required_existing_tags)
        }
      },
      {
        Sid      = "CreateRoutesInOwnedProdRouteTables"
        Effect   = "Allow"
        Action   = ["ec2:CreateRoute"]
        Resource = "arn:aws:ec2:${var.aws_region}:${var.aws_account_id}:route-table/*"
        Condition = {
          StringEquals = merge({ "aws:RequestedRegion" = var.aws_region }, local.required_existing_tags)
        }
      },
      {
        Sid      = "TagOnlyTheProdStorageBucket"
        Effect   = "Allow"
        Action   = ["s3:PutBucketTagging"]
        Resource = local.storage_bucket_arn
        Condition = {
          StringEquals = {
            "aws:RequestedRegion" = var.aws_region
            "s3:ResourceAccount"  = var.aws_account_id
          }
        }
      },
      {
        Sid      = "CreateOnlyTheProdInstanceRole"
        Effect   = "Allow"
        Action   = ["iam:CreateRole", "iam:TagRole"]
        Resource = local.instance_role_arn
        Condition = {
          StringEquals = merge({
            "aws:RequestTag/Name" = "${var.name_prefix}-web-instance-role"
          }, local.required_request_tags)
          "ForAllValues:StringEquals" = {
            "aws:TagKeys" = ["Environment", "ManagedBy", "Name", "Owner", "Project"]
          }
        }
      },
      {
        Sid      = "CreateOnlyTheProdInstanceProfile"
        Effect   = "Allow"
        Action   = ["iam:CreateInstanceProfile", "iam:TagInstanceProfile"]
        Resource = local.instance_profile_arn
        Condition = {
          StringEquals = merge({
            "aws:RequestTag/Name" = "${var.name_prefix}-web-instance-profile"
          }, local.required_request_tags)
          "ForAllValues:StringEquals" = {
            "aws:TagKeys" = ["Environment", "ManagedBy", "Name", "Owner", "Project"]
          }
        }
      },
      {
        Sid    = "ManageOwnedProdInstanceProfile"
        Effect = "Allow"
        Action = [
          "iam:AddRoleToInstanceProfile"
        ]
        Resource = local.instance_profile_arn
        Condition = {
          StringEquals = local.required_existing_tags
        }
      }
    ]
  })
}

resource "aws_iam_role_policy_attachment" "prod_resource_lifecycle" {
  count = var.environment == "prod" ? 1 : 0

  role       = aws_iam_role.this.name
  policy_arn = aws_iam_policy.prod_resource_lifecycle[0].arn
}
