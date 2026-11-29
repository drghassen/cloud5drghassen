output "github_terraform_test_validation_role_arn" {
  description = "Dedicated read-only GitHub OIDC role for TEST runtime validation."
  value       = aws_iam_role.validation.arn
}
