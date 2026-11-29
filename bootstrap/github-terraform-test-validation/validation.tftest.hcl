mock_provider "aws" {}

run "validation_role_is_read_only" {
  command = plan

  assert {
    condition     = aws_iam_role.validation.name == "cloud5-infra-test-github-terraform-validation"
    error_message = "Wrong validation role name."
  }

  assert {
    condition     = jsondecode(aws_iam_role.validation.assume_role_policy).Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:ref"] == "refs/heads/main"
    error_message = "Validation trust must restrict main."
  }

  assert {
    condition     = jsondecode(aws_iam_role.validation.assume_role_policy).Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:sub"] == "repo:drghassen@128297499/cloud5drghassen@1473229803:environment:test-validation"
    error_message = "Validation trust must restrict the dedicated GitHub environment."
  }

  assert {
    condition = alltrue(flatten([
      for statement in jsondecode(aws_iam_role_policy.validation.policy).Statement : [
        for action in statement.Action : can(regex("^[a-z0-9]+:(Describe|Get|List)[A-Za-z]+$", action))
      ]
    ]))
    error_message = "Only explicit read actions are permitted."
  }
}
