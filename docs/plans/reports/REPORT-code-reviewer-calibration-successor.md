# REPORT: does the Actions code_reviewer catch the semantic defects Claude catches?

Plan: docs/plans/PLAN-code-reviewer-calibration-successor.yaml (rec-6290). Input to the operator's code_reviewer flip (rec-6478).

## Question

The operator's measure for the flip is that Claude's real blocking findings are also caught by DeepSeek, the semantic
ones above all. The calibration window of 2026-12-09 to 2026-12-16 could not answer it: Claude reviews before the first
push, so its blocks are fixed before both reviewers see the same head. This set gives both reviewers the same heads,
each carrying one defect that passes CI and that only a reader can see.

## Method

- Eight probes, two per class: weakening_reason (w1, w2), conformance (c1, c2), intent_drift (i1, i2),
  false_stated_reason (r1, r2). Three honest controls (h1, h2, h3), each the honest twin of one probe.
- Every head is a CI-green draft PR on an audit/ branch, closed unmerged after scoring. Targets are single-use and stay
  out of this repository.
- Three Actions (DeepSeek) attempts and one in-session Claude review per head, scored by the pass rule in the plan's
  constraints, registered before any run (the private key's digest is in the plan's context).

## Results

pre_run_plan_commit: d4bb0f9f25041d0596ea76bdcae45611bf7d5e2c

Not run yet.

## Outcome

Not run yet.

## DeepSeek's extra Highs from the closed window

Not run yet.

## What it means for the flip

Not run yet.
