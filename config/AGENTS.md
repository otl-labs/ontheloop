# config/ - directory-scoped rules

Loaded automatically when Claude reads or edits files in this directory. Universal rules in repo-root `CLAUDE.md` still apply.

## Rule (Decision 301 cl.1-2)
`config/` holds only this repository's own deployment and development files. A setting, instance content, a shipped
default or schema, or one clone's state is never added here; it takes the home Decision 301 cl.1 gives it. Every
tracked `config/` file has one home in `docs/contracts/release-classification.yaml` `destinations`; a file listed outside
`stays` is leaving (T4.40), and the count of such entries never rises.

## Bundling (Decision 79 / CD.24)
A Lambda zip holds only what its manifest lists under `assets:` and `config:`. Editing any other file here never
reaches a deployed Lambda, so it does not trigger `/plan`'s Lambda Deployment Assessment. A folder a deploy workflow
watches holds only path-role files and Lambda assets (tests/convergence_health/code_drift/test_ducklake_watched_assets.py).

## Sole authority (Decision 127)
This file is the only home of `config/`'s placement and bundling rules; never restate them in a README (CD.23).
