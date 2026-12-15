# config/ - directory-scoped rules

Loaded automatically when Claude reads or edits files in this directory. Universal rules in repo-root `CLAUDE.md` still apply.

## Zones (T-1.7; port folders, Decision 301 cl.3)
- Root: `config.yaml` (gitignored) and `config.personal.yaml`, loaded by `src.common.config`. BUNDLED into Lambda zips.
- `lambda/<name>/`: per-Lambda payloads, BUNDLED into that Lambda's zip by `scripts/build_lambda.py`.
- `<port>/` (today `ops_verbs/`): port data a Lambda manifest lists under `assets:`, BUNDLED into those zips. It holds
  only path-role files and Lambda assets, since the folder wakes DuckLake deploys
  (tests/convergence_health/code_drift/test_ducklake_watched_assets.py). Interim: shipped schemas leave `config/` for
  release package data (T4.40 c50, rec-6118; Decision 301 cl.1).
- `agent/<consumer>/`: agent and CI config (DQ rules, executor prompts, verification registry, baselines). Never bundled.

## Invariant: config/agent/ is never Lambda-bundled
A zip holds only root config, its `config/lambda/<name>/` payload and its manifest's port-folder assets (Decision 79 /
CD.24). Editing `config/agent/**` changes agent and CI behaviour, never a deployed Lambda, so it does not trigger
`/plan`'s Lambda Deployment Assessment.

## Sole authority (Decision 127)
This file is the only home of `config/`'s placement and bundling rules; never restate them in a README (CD.23).
