data "aws_caller_identity" "current" {}

locals {
  bucket_name       = "${var.name_prefix}-storage-${data.aws_caller_identity.current.account_id}"
  bucket_arn        = "arn:aws:s3:::${local.bucket_name}"
  bucket_object_arn = "${local.bucket_arn}/*"
}

resource "aws_s3_bucket" "this" {
  #checkov:skip=CKV_AWS_18:Access logging needs a separate log bucket and retention policy, deferred from this demo.
  #checkov:skip=CKV_AWS_144:Cross-region replication requires a second region and bucket, outside this single-region demo.
  #checkov:skip=CKV_AWS_145:SSE-S3 is explicitly enabled; customer-managed KMS encryption is deferred due to request costs.
  #checkov:skip=CKV2_AWS_62:No event consumer is in scope for the demo bucket.
  bucket        = local.bucket_name
  force_destroy = false

  tags = merge(var.common_tags, {
    Name = "${var.name_prefix}-storage"
  })
}

resource "aws_s3_bucket_public_access_block" "this" {
  bucket = local.bucket_name

  depends_on = [aws_s3_bucket.this]

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "this" {
  bucket = local.bucket_name

  depends_on = [aws_s3_bucket.this]

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_versioning" "this" {
  bucket = local.bucket_name

  depends_on = [aws_s3_bucket.this]

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "this" {
  bucket = local.bucket_name

  depends_on = [aws_s3_bucket.this]

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "this" {
  bucket = local.bucket_name

  rule {
    id     = "expire-old-versions-and-incomplete-uploads"
    status = "Enabled"

    filter {
      prefix = ""
    }

    noncurrent_version_expiration {
      noncurrent_days = 90
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }

  depends_on = [aws_s3_bucket.this, aws_s3_bucket_versioning.this]
}

resource "aws_s3_bucket_policy" "this" {
  bucket = local.bucket_name

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "DenyInsecureTransport"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource = [
        local.bucket_arn,
        local.bucket_object_arn,
      ]
      Condition = {
        Bool = {
          "aws:SecureTransport" = "false"
        }
      }
    }]
  })

  depends_on = [aws_s3_bucket.this, aws_s3_bucket_public_access_block.this]
}
