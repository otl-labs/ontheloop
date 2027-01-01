---
name: closing-list-review
description: Use only when asked to review one closing list of recs; never for a code or plan-file review.
---

# closing-list-review

In-session twin of closing_list_reviewer. Its task is the prompt_template of
docs/contracts/personas/closing_list_reviewer.yaml: apply it to one list under docs/plans/closing-lists/, reading main. An
in-session result closes nothing; the operator approves each list.

Verdict: PROCEED | REVISE

Deterministic rule: REVISE iff any blocking finding, else PROCEED.

End with one line, one findings item per finding, in order:

PERSONA_RESULT: {"verdict": "[PROCEED|REVISE]", "subject_sha": "[git rev-parse HEAD]", "subject_dirty": [true|false], "findings": [{"id": "[rec-N:security|rec-N:not_public|rec-N:claim|whole-list]", "severity": "[blocking|nit]", "origin": "judgement", "anchor": "[the rec id, or whole-list]"}]}
