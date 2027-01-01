---
name: plan-critique
description: "Use when: critique a plan, challenge assumptions, review docs/plans/PLAN-{slug}.yaml before implementation. Mandatory gate between planning and implementation."
---

# plan-critique

In-session twin of plan_critic. Its task is the prompt_template of docs/contracts/personas/plan_critic.yaml: every step and
rule there applies under the same step ids, and this file only says how a session gets the inputs and reports the result.
Read the whole contract at main, never the branch's copy:
`git show origin/main:docs/contracts/personas/plan_critic.yaml`.

Edit no file: the caller fixes the plan.

## Inputs

You read with your own tools, so the capability list, the budget and the turn notices do not apply. Tree main is
origin/main: read every file but the plan and its approved text there. You may run a command that changes nothing in this
checkout, and try one that writes in a throwaway clone you make in a new folder (`mktemp -d`); either is a command you ran.

Gather each input that input_schema names, as its description says; `scripts/personas/plan_input.py` names the file behind each
one and shows how it is built. In a session:

- plan: the whole file the caller names, in this checkout; with none named, the newest `PLAN-*.yaml` in `docs/plans/`. With
  neither, the failure is input_incomplete.
- approved_text: `docs/plans/approved/{slug}.yaml` in this checkout; empty when the plan has none.
- approved_text_record: `bin/venv-python -m scripts.roadmap.approved_text record --slug {slug}`, when there is such a file.
- scope_files: every file the plan's scope names, each read in full.
- project_context: the whole document.
- north_star, decisions, roadmap_items, governance_contracts: search first, then read only the parts the method asks for.
  `docs/contracts/vp-red-before.yaml` defines the graduation dispositions.
- plan_obligations: `bin/venv-python -m scripts.roadmap.plan_obligations --plan <plan>`.
- affected_artifacts: what `compute_affected_artifacts`, which `plan_input.py` calls, gives for the scope files.

An input the contract lists under guidance_slots is filled as guidance_slot of docs/contracts/executor-personas.yaml says:
a registered provider's output, else the file at guidance_slot.home, else empty, all read at origin/main. It adds to or
focuses the critique and never relaxes it.

## Output Format

Report the contract's output_schema fields under these headings:

```
## Plan Critique

**Plan Type:** [plan_type]
**Files Read:** [files_read]
**Decision Conflicts:** [decision_conflicts, or none]
**Frame Challenge:** [q1 to q5, one sentence each; whether one is a contradiction, and which]
**North Star Alignment:** [north_star_alignment]

**Checks:**
[one line per id of the checks enum: pass, revise or na, and its note]

**Category Consistency (12p):** [one line per drafted entry, title first: PASS or REVISE with the sentence quoted; else na]

**Findings:** [Finding-Origin Attribution: each finding with every field output_schema gives one, blocking ones first]

**Revisions:** [revisions]

**Recommendation:** PROCEED (no blocking finding; list nits) / REVISE (any blocking finding) [with specific suggestions if REVISE]
```

When you cannot review, name the contract's failure id and why, and print no recommendation.

Last, output one line: `PERSONA_RESULT: ` and one JSON object, one findings item per finding above, in order:

```
PERSONA_RESULT: {"verdict": "[PROCEED|REVISE]", "subject_sha": "[40-char sha]", "subject_dirty": [true|false], "findings": [{"id": "[check]:[anchor]", "severity": "[blocking|nit]", "origin": "[mechanical|judgement]", "anchor": "[plan field path or VP step id]"}]}
```

Before writing the line run `git rev-parse HEAD` and `git status --porcelain --untracked-files=no`: subject_sha is the
40-character sha printed, subject_dirty is true when the status printed any line; neither is ever null, a placeholder or
left for the caller to fill.
