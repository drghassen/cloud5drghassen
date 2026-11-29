#!/usr/bin/env python3
"""Contract tests for the single .github/workflows/terraform.yml CI/CD pipeline."""

from __future__ import annotations

import unittest
import re
from pathlib import Path


class WorkflowContractTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(__file__).resolve().parents[2]
        self.workflows = self.root / ".github" / "workflows"
        self.terraform_yml = self.workflows / "terraform.yml"

    def read_workflow(self) -> str:
        return self.terraform_yml.read_text(encoding="utf-8")

    def test_test_observability_mock_checks_are_wired(self) -> None:
        job = self.read_workflow().split("  terraform-module-tests:", 1)[1].split("\n  plan-dev:", 1)[0]
        self.assertIn("terraform -chdir=environments/test init -backend=false -input=false -lockfile=readonly", job)
        self.assertIn("terraform -chdir=environments/test test -filter=observability.tftest.hcl", job)
        self.assertIn("terraform -chdir=environments/test test -filter=observability.tftest.hcl", (self.root / "scripts/check.sh").read_text(encoding="utf-8"))
        powershell = (self.root / "scripts/check.ps1").read_text(encoding="utf-8")
        self.assertRegex(powershell, r"terraform -chdir=environments/test test '-filter=observability\.tftest\.hcl'\s+if \(\$LASTEXITCODE -ne 0\)")
        self.assertIn('set -euo pipefail', (self.root / "scripts/check.sh").read_text(encoding="utf-8"))

    def test_actions_are_sha_pinned_and_oidc_account_is_restricted(self) -> None:
        for path in self.workflows.glob("*.yml"):
            text = path.read_text(encoding="utf-8")
            for reference in re.findall(r"(?m)^\s*(?:-\s*)?uses:\s*([^\s#]+)", text):
                if path == self.terraform_yml and reference == "$/.github/workflows/test-validation.yml":
                    continue  # Same-commit local reusable workflow; external actions remain pinned.
                self.assertRegex(reference, r"^[^@]+@[0-9a-f]{40}$", f"{path}: {reference}")
            blocks = re.findall(r"uses: aws-actions/configure-aws-credentials@[^\n]+\n\s+with:\n((?:[ \t]+[^\n]+\n)+)", text)
            self.assertEqual(len(blocks), text.count("uses: aws-actions/configure-aws-credentials@"))
            for block in blocks:
                self.assertIn("allowed-account-ids: '326553917564'", block)

    def test_terraform_oidc_identity_is_checked_immediately(self) -> None:
        text = self.read_workflow()
        for env in ("dev", "test", "prod"):
            for kind in ("plan", "apply"):
                marker = f"role-session-name: terraform-{env}-{kind}"
                after = text.split(marker, 1)[1]
                self.assertRegex(after, rf"^\n\s+allowed-account-ids: '326553917564'\n\s*\n\s+- name: Verify AWS identity \({env} {kind}\)\n\s+run: python3 scripts/gha/verify_aws_identity.py {env} {kind}\n")

    def test_single_workflow_file_matches_spec_layout(self) -> None:
        files = sorted(p.name for p in self.workflows.glob("*.y*ml"))
        self.assertEqual(files, ["s3-security-validation.yml", "terraform.yml", "test-validation.yml"])

    def test_security_controls_remain_explicit(self) -> None:
        text = self.read_workflow()
        self.assertNotIn("pull_request_target", text)
        self.assertNotIn("continue-on-error", text)
        self.assertNotIn("AWS_ACCESS_KEY", text)
        self.assertNotIn("secrets: inherit", text)
        self.assertNotIn("terraform destroy", text)
        self.assertIn("persist-credentials: false", text)

    def test_current_scans_are_preserved(self) -> None:
        text = self.read_workflow()
        self.assertIn("gitleaks dir --redact --no-banner .", text)
        self.assertIn("pre-commit run checkov --all-files", text)
        self.assertIn("tflint --recursive --minimum-failure-severity=error", text)
        self.assertIn("zizmorcore/zizmor-action@", text)

    def test_pdf_mandatory_steps_and_commands_present(self) -> None:
        text = self.read_workflow()
        self.assertIn("pull_request:", text)
        self.assertIn("workflow_dispatch:", text)
        self.assertIn("aws-actions/configure-aws-credentials@", text)
        self.assertIn("terraform fmt -check -recursive", text)
        self.assertIn("init -input=false", text)
        self.assertIn("validate", text)
        self.assertIn("-out=tfplan", text)
        self.assertIn("aws s3api put-object", text)
        handoff = (self.root / "scripts/gha/verify_plan_handoff.sh").read_text(encoding="utf-8")
        self.assertIn("aws s3api get-object", handoff)
        self.assertIn("--version-id", handoff)
        self.assertIn("sha256sum --check", handoff)
        self.assertIn("apply -input=false tfplan", text)

    def test_environments_and_oidc_gates(self) -> None:
        text = self.read_workflow()
        for env in ("dev", "test", "prod"):
            self.assertIn(f"environment: {env}-plan", text)
            self.assertIn(f"environment: {env}", text)
            self.assertIn(f"environments/{env}", text)
        self.assertIn("github.ref == 'refs/heads/main'", text)

    def test_generated_apply_policy_size_is_checked(self) -> None:
        self.assertIn("python3 scripts/gha/check_iam_apply.py", self.read_workflow())

    def test_dev_handoff_and_environment_contract(self) -> None:
        text = self.read_workflow()
        plan = text.split("  plan-dev:", 1)[1].split("  apply-dev:", 1)[0]
        dev = text.split("  apply-dev:", 1)[1].split("  plan-test:", 1)[0]
        names = {"plan_bucket": "PLAN_BUCKET", "plan_key": "PLAN_KEY", "plan_version": "PLAN_VERSION",
                 "plan_sha": "PLAN_SHA", "commit_sha": "PLAN_COMMIT", "run_id": "PLAN_RUN_ID",
                 "run_attempt": "PLAN_RUN_ATTEMPT", "environment": "PLAN_ENVIRONMENT"}
        for output, variable in names.items():
            self.assertIn(f"{output}: ${{{{ steps.store_plan.outputs.{output} }}}}", plan)
            self.assertIn(f"{variable}: ${{{{ needs.plan-dev.outputs.{output} }}}}", dev)
        self.assertIn("- plan-dev", dev)
        self.assertIn("environment: dev\n", dev)
        self.assertIn("github.ref == 'refs/heads/main'", dev)
        self.assertIn("github.event_name == 'workflow_dispatch' && inputs.environment == 'dev' && inputs.apply", dev)
        self.assertNotIn("TERRAFORM_APPROVED_PLAN_SHA256", dev)
        self.assertNotIn("TERRAFORM_APPROVED_COMMIT_SHA", dev)
        self.assertIn("TERRAFORM_DESTRUCTION_APPROVAL", dev)
        self.assertLess(dev.index("bash scripts/gha/verify_plan_handoff.sh"), dev.index("check_plan_ownership.py"))
        self.assertLess(dev.index("check_plan_ownership.py"), dev.index("terraform -chdir=environments/dev apply"))
        for env in ("prod",):
            job = text.split(f"  apply-{env}:", 1)[1].split("\n  plan-", 1)[0]
            self.assertNotIn("TERRAFORM_APPROVED_PLAN_SHA256", job)
            self.assertNotIn("TERRAFORM_APPROVED_COMMIT_SHA", job)
            self.assertIn("environment: prod", job)
            for field in ("commit_sha", "run_id", "run_attempt", "environment"):
                self.assertIn(f"needs.plan-prod.outputs.{field}", job)
            self.assertIn("TERRAFORM_DESTRUCTION_APPROVAL", job)
        self.assertNotIn("actions/upload-artifact", text)

    def test_public_repository_does_not_publish_or_apply_plan_artifacts(self) -> None:
        text = self.read_workflow()
        self.assertNotIn("actions/upload-artifact", text)
        self.assertNotIn("actions/download-artifact", text)
        self.assertNotIn("plan.txt", text)
        self.assertNotIn("TERRAFORM_S3_PLAN_HANDOFF_ENABLED", text)
        self.assertEqual(text.count("vars.TERRAFORM_APPROVED_PLAN_SHA256"), 0)
        self.assertEqual(text.count("vars.TERRAFORM_APPROVED_COMMIT_SHA"), 0)
        for field in ("commit_sha", "run_id", "run_attempt", "environment"):
            self.assertIn(f"needs.plan-dev.outputs.{field}", text)
        for env in ("dev", "test", "prod"):
            self.assertEqual(text.count(f"vars.TERRAFORM_{env.upper()}_S3_PLAN_HANDOFF_ENABLED == 'true'"), 7 if env == "test" else 3)
            self.assertIn(f"github.event_name == 'workflow_dispatch' && inputs.environment == '{env}' && inputs.apply", text)
            self.assertIn(f'bash scripts/gha/private_terraform.sh {env} plan', text)
            self.assertIn(f'terraform -chdir=environments/{env} plan -input=false', text)
            self.assertIn(f'name: Report Terraform plan actions ({env})', text)
            self.assertIn(f'cloud5/ci-plans/v1/{env}/${{GITHUB_RUN_ID}}/${{GITHUB_RUN_ATTEMPT}}/tfplan', text)
            self.assertIn(f'cloud5/ci-plans/v1/{env}/${{GITHUB_RUN_ID}}/${{GITHUB_RUN_ATTEMPT}}/diagnostics/plan.log', text)
        self.assertEqual(text.count("bash scripts/gha/verify_plan_handoff.sh"), 4)
        for env in ("dev", "test", "prod"):
            job = text.split(f"  plan-{env}:", 1)[1].split(f"  apply-{env}:", 1)[0]
            condition = job.split("    if: >-", 1)[1].split("    runs-on:", 1)[0]
            self.assertNotIn("pull_request", condition)
            self.assertIn("github.ref == 'refs/heads/main'", condition)

    def test_ownership_gate_precedes_each_saved_plan_apply(self) -> None:
        text = self.read_workflow()
        for env in ("dev", "test", "prod"):
            gate = f"python3 scripts/gha/check_plan_ownership.py --environment {env} --plan environments/{env}/tfplan"
            apply = f"terraform -chdir=environments/{env} apply -input=false tfplan"
            self.assertIn(gate, text)
            self.assertLess(text.index(gate), text.index(apply))
            job = text.split(f"  apply-{env}:", 1)[1].split("\n  plan-", 1)[0]
            if env == "dev":
                self.assertNotIn("Require private Apply diagnostics (dev)", job)
                preflight = "bash scripts/gha/dev_diagnostics.sh preflight"
                self.assertIn(preflight, job)
                self.assertLess(job.index("Configure AWS credentials (OIDC)"), job.index(preflight))
                self.assertLess(job.index(preflight), job.index("bash scripts/gha/verify_plan_handoff.sh"))
                self.assertLess(job.index(preflight), job.index(gate))
                self.assertLess(job.index(gate), job.index(apply))
                self.assertIn("bash scripts/gha/dev_diagnostics.sh gate", job)
                self.assertIn("bash scripts/gha/dev_diagnostics.sh apply", job)
            elif env == "test":
                preflight = "bash scripts/gha/test_diagnostics.sh preflight"
                self.assertLess(job.index("Verify AWS identity (test apply)"), job.index(preflight))
                self.assertLess(job.index(preflight), job.index("bash scripts/gha/verify_plan_handoff.sh"))
                self.assertIn("bash scripts/gha/test_diagnostics.sh gate", job)
                self.assertIn("bash scripts/gha/test_diagnostics.sh apply", job)
                self.assertLess(job.index(gate), job.index("Verify final saved plan hash (test)"))
                self.assertLess(job.index("Verify final saved plan hash (test)"), job.index(apply))
                self.assertNotIn("TERRAFORM_APPROVED_PLAN_SHA256", job)
            else:
                preflight = "bash scripts/gha/prod_diagnostics.sh preflight"
                self.assertNotIn("PROD Apply is blocked", job)
                self.assertIn(preflight, job)
                self.assertLess(job.index("Configure AWS credentials (OIDC)"), job.index(preflight))
                self.assertLess(job.index(preflight), job.index(gate))
                self.assertLess(job.index(gate), job.index("Verify final saved plan hash (prod)"))
                self.assertLess(job.index("Verify final saved plan hash (prod)"), job.index(apply))
                self.assertIn("bash scripts/gha/prod_diagnostics.sh gate", job)
                self.assertIn("bash scripts/gha/prod_diagnostics.sh apply", job)

    def test_test_automatic_handoff_is_dispatch_and_flag_guarded(self) -> None:
        text = self.read_workflow()
        plan = text.split("  plan-test:", 1)[1].split("  apply-test:", 1)[0]
        apply = text.split("  apply-test:", 1)[1].split("  plan-prod:", 1)[0]
        condition = apply.split("    if: >-", 1)[1].split("    runs-on:", 1)[0]
        for expected in ("vars.TERRAFORM_TEST_S3_PLAN_HANDOFF_ENABLED == 'true'", "github.ref == 'refs/heads/main'", "github.event_name == 'workflow_dispatch'", "inputs.environment == 'test'", "inputs.apply"):
            self.assertIn(expected, condition)
        self.assertNotIn("push", condition)
        self.assertNotIn("pull_request", condition)
        for field in ("commit_sha", "run_id", "run_attempt", "environment"):
            self.assertIn(f"{field}: ${{{{ steps.store_plan.outputs.{field} }}}}", plan)
            self.assertIn(f"needs.plan-test.outputs.{field}", apply)
        self.assertIn("vars.TERRAFORM_TEST_S3_PLAN_HANDOFF_ENABLED == 'true'", plan)
        self.assertLess(plan.index('test "$GITHUB_RUN_ATTEMPT" = "1"'), plan.index("Configure AWS credentials (OIDC)"))
        self.assertLess(apply.index('test "$GITHUB_RUN_ATTEMPT" = "1"'), apply.index("Configure AWS credentials (OIDC)"))
        self.assertIn("python3 scripts/gha/summarize_plan.py", plan)
        self.assertIn("-lockfile=readonly", plan)


if __name__ == "__main__":
    unittest.main()
