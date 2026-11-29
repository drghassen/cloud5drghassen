output "alb_security_group_id" {
  description = "Security group ID attached to the public ALB."
  value       = aws_security_group.alb.id
}

output "web_security_group_id" {
  description = "Security group ID attached to private web instances."
  value       = aws_security_group.web.id

  depends_on = [
    aws_vpc_security_group_ingress_rule.web_from_alb,
    aws_vpc_security_group_egress_rule.web_https,
    aws_vpc_security_group_egress_rule.alb_to_web
  ]
}

output "web_instance_profile_name" {
  description = "Instance profile for private web instances."
  value       = aws_iam_instance_profile.web_instance.name

  depends_on = [
    aws_iam_role_policy_attachment.systems_manager
  ]
}

output "web_instance_role_arn" {
  description = "IAM role ARN assumed by private web instances."
  value       = aws_iam_role.web_instance.arn
}
