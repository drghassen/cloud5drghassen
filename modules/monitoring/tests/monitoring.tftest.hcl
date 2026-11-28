mock_provider "aws" {}

run "test_alarm_destinations" {
  command = plan

  variables {
    name_prefix            = "cloud5-infra-test"
    aws_region             = "eu-west-1"
    common_tags            = { Owner = "drghassen", Project = "terraform-cloud-project", Environment = "test", ManagedBy = "Terraform" }
    alb_arn                = "arn:aws:elasticloadbalancing:eu-west-1:326553917564:loadbalancer/app/cloud5-infra-test-alb/1234567890123456"
    target_group_arn       = "arn:aws:elasticloadbalancing:eu-west-1:326553917564:targetgroup/cloud5-infra-test-web-tg/1234567890123456"
    autoscaling_group_name = "cloud5-infra-test-web-asg"
    db_instance_identifier = "cloud5-infra-test-postgres"
    minimum_healthy_hosts  = 2
    alarm_actions          = ["arn:aws:sns:eu-west-1:326553917564:cloud5-infra-test-alerts"]
  }

  assert {
    condition = (
      toset(keys(aws_cloudwatch_metric_alarm.this)) == toset(["healthy-hosts-low", "alb-5xx-high", "ec2-cpu-high", "rds-storage-low"]) &&
      alltrue([for key, alarm in aws_cloudwatch_metric_alarm.this :
        alarm.alarm_name == "cloud5-infra-test-${key}" && alarm.actions_enabled &&
        toset(alarm.alarm_actions) == toset(["arn:aws:sns:eu-west-1:326553917564:cloud5-infra-test-alerts"]) &&
        toset(alarm.ok_actions) == toset(["arn:aws:sns:eu-west-1:326553917564:cloud5-infra-test-alerts"]) &&
        (alarm.insufficient_data_actions == null || length(alarm.insufficient_data_actions) == 0)
      ])
    )
    error_message = "All four TEST alarms must send only ALARM and OK actions to the TEST topic."
  }
}
