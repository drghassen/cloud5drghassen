mock_provider "aws" {
  override_during = plan
  mock_data "aws_caller_identity" {
    defaults = { account_id = "326553917564" }
  }
  mock_resource "aws_lb" {
    defaults = { arn = "arn:aws:elasticloadbalancing:eu-west-1:326553917564:loadbalancer/app/cloud5-infra-test-alb/1234567890123456" }
  }
  mock_resource "aws_lb_target_group" {
    defaults = { arn = "arn:aws:elasticloadbalancing:eu-west-1:326553917564:targetgroup/cloud5-infra-test-web-tg/1234567890123456" }
  }
}

run "test_observability_wiring" {
  command = plan

  assert {
    condition = (
      module.notifications.topic_name == "cloud5-infra-test-alerts" &&
      module.notifications.topic_arn == "arn:aws:sns:eu-west-1:326553917564:cloud5-infra-test-alerts" &&
      module.monitoring.dashboard_name == "cloud5-infra-test-operations" &&
      toset(keys(module.monitoring.alarm_arns)) == toset(["healthy-hosts-low", "alb-5xx-high", "ec2-cpu-high", "rds-storage-low"])
    )
    error_message = "TEST must connect its own SNS topic, dashboard and four expected alarms."
  }
}
