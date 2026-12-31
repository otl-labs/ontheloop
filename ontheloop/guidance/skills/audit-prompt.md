# Audit-prompt guidance for this repository

Applies to the `audit-prompt` skill and the `/audit` command.

## Canonical Prompt Anatomy, row 5 (SETUP)

In this repo the canonical executor cache-gen command to pin is `bin/venv-python -m scripts.session.preflight --roadmap-detail full` (populates `ontheloop/.local/logs/.preflight-report.json`).

## Recon Dossier, item 6 (dedup pointers)

Extract these with targeted projections, never full-file reads of the large sources: a `bin/venv-python -c`
`yaml.safe_load` projection over `docs/ROADMAP-PLATFORM.yaml` (`candidate_decisions[]` +
`tier_items[]`), `rg` over `^## Decision` headers in `docs/DECISIONS.md`, and
`bin/venv-python -m scripts.recs_related --terms` for recommendations.

## Commit / PR mechanics (for the generated prompt)

This is a deliberate, documented exception to the AGENTS.md `claude/*` session-branch
rule: the executor session needs a clean two-file diff off the audited base. The CI
signal-green comment wake fires only on `claude/*` PRs -- irrelevant here, because the
executor ends its turn without merging; the human disposes of the PR.

Note that repo-wide validation is advisory outside CI in this repo: a clean YAML parse of the
two deliverables is the real pre-push gate; an unrelated `validate --pre` failure is recorded
in `meta.contract_notes`, never fixed (write boundary).

## /audit command

- For canonical git-ops (branching, rebase, PR/CI/merge flow), see `docs/contracts/git-ops.yaml`.
- Step 2: the harness-assigned session branch is `claude/...`.
- Step 6: the `audit({slug}):` prefix is registered in `docs/contracts/git-ops.yaml`'s commit-message conventions table.
- Step 8: the event-driven flow is the one from `docs/contracts/git-ops.yaml`.
