---
name: terraform-plan-review
description: Use only when asked to review one Terraform plan digest before an apply; never for a code or plan-file review.
---

# terraform-plan-review

In-session twin of terraform_plan_reviewer. Its task is the prompt_template of
docs/contracts/personas/terraform_plan_reviewer.yaml: apply it to a digest from scripts/ci/terraform_plan_digest.py, the
code change and the plan's purpose, never to plan.json, state or a Terraform value. An in-session result alone never releases any apply.

Verdict: PROCEED | REVISE

Deterministic rule: REVISE iff any blocking finding, else PROCEED.

End with one line, one findings item per finding, in order:

PERSONA_RESULT: {"verdict": "[PROCEED|REVISE]", "subject_sha": "[git rev-parse HEAD]", "subject_dirty": [true|false], "findings": [{"id": "[digest:N|change:N|whole-plan]", "severity": "[blocking|nit]", "origin": "judgement", "anchor": "[the quoted line]"}]}
