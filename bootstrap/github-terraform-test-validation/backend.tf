terraform {
  backend "s3" {
    key          = "bootstrap/drghassen/test-validation/terraform.tfstate"
    region       = "eu-west-1"
    encrypt      = true
    use_lockfile = true
  }
}
