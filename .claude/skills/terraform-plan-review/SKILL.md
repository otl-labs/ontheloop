---
name: terraform-plan-review
description: Use only when asked to review one names-only Terraform plan digest before an apply; never for a code or plan-file review.
---

# terraform-plan-review

In-session twin of the terraform_plan_reviewer persona. Its task is the prompt_template of
docs/contracts/personas/terraform_plan_reviewer.yaml: apply it to a digest printed by scripts/ci/terraform_plan_digest.py,
never to plan.json, state or a Terraform value. It gates nothing: an in-session result never releases an apply.

Verdict: PROCEED | REVISE

Deterministic rule: REVISE iff any blocking finding, else PROCEED.
