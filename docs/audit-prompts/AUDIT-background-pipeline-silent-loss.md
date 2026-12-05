# AUDIT PROMPT: Silent loss in background pipelines -- work that is deferred, capped, skipped, cancelled, expired or never triggered without anything going red

Execute this prompt exactly as written. It is self-contained: do not ask clarifying questions. Every
ambiguity has a pinned rule or a named degraded path below.

## 1. TASK

Audit the background pipelines of this repository (otl-labs/ontheloop) for SILENT LOSS: a unit of work
(a workflow run, artifact, recommendation, closure, verdict, alarm or scheduled tick) that a pipeline
should handle but that is instead deferred, capped, skipped, cancelled, expired or never triggered while
every signal stays green. Also assess two adjacent properties: external timings and volumes that a
pipeline assumes rather than measures, and the absence of reconciliation against an independent count.
The surfaces are S1-S7 (Section 4) plus any further pipeline you admit under the scope rule. You answer
Q1-Q8 (Section 7), rate each surface on VD1-VD7 (Section 8), and adjudicate the candidate observations
(Section 2). The deliverables are exactly two files:
`audits/background-pipeline-silent-loss-<sha>.yaml` and `audits/background-pipeline-silent-loss-<sha>.md`
(Section 14), opened as one pull request (Section 16). The ONLY files you create or modify in the
repository tree are those two deliverables; regenerating gitignored local caches per Section 5 is
expected and does not breach this. You do not file or update recommendations: each finding carries a
rec draft (or `null` where Section 2 says so) that the human's session files afterwards. You draft; the
human disposes.

Background (why this audit exists): a sweep that sends LLM-persona telemetry
(`scripts/personas/telemetry_send.py`, `.github/workflows/persona-telemetry-send.yml`) captured about 26%
of the model calls an egress proxy logged for one day. Its hourly cron fired about once a day; each
sweep stopped taking runs at a GET cap and counted the rest as `deferred`, which is not a failure;
results artifacts keep one day, so skipped runs aged out unseen while every sweep stayed green. The
design passed planning, plan critique, code review and live verification. Its plan assumed about
85-100 runs a day (`docs/plans/PLAN-persona-telemetry-send.yaml:397`); the measured figure for
2026-12-02 was 292. That pipeline is already owned (Section 13) and is CONTEXT ONLY here. Your job is
to find where else the same shape, or an adjacent one, exists.

## 2. CANDIDATE OBSERVATIONS vs VERDICTS -- THE EPISTEMIC CONTRACT

This prompt hands you FACTS (Section 10) and CANDIDATE hypotheses (below). It hands you no verdicts.
ASSUME NO CANDIDATE IS A REAL DEFECT UNTIL YOU TRACE IT. A run that merely confirms the candidates
below has failed. Equally, a run that dismisses them without tracing has failed.

Definitions used below: an OWNING ITEM is an open rec, roadmap tier item or Decision whose scope names
the same pipeline and the same defect (Section 13 says how to search). It COVERS a defect when its
acceptance or criterion, once met, would remove the defect.

Adjudicate EVERY candidate K1-K20 into exactly one of the rows below; apply the FIRST row that matches.
- CONFIRMED-defect whose cause is GitHub's cron delivery and that the scheduler move (rec-5113,
  rec-5971) would remove: if it should change that rec's order or acceptance -> a `findings[]` entry,
  `classification: planned-insufficient`, `prior_coverage: extends:rec-5113`,
  `migration: fixed-by-migration`, `rec_draft: null`; otherwise -> a `migration_inputs[]` entry
  (Section 14), which is outside the counting invariant.
- CONFIRMED-defect, no owning item -> a `findings[]` entry, `classification: novel`,
  `prior_coverage: new`.
- CONFIRMED-defect, an owning item exists but does NOT cover it -> a `findings[]` entry,
  `classification: planned-insufficient`, `prior_coverage: extends:<item id>`.
- CONFIRMED-defect, an owning item that is an OPEN REC covers it, but the rec's `priority` is lower than
  the priority this finding's severity maps to (critical -> Critical, high -> High, medium -> Medium,
  low -> Low) -> a `findings[]` entry, `classification: planned-unbuilt`,
  `prior_coverage: underprioritised:<rec id>`, `change_type: reprioritise`, `proposed_change` naming the
  new priority, `acceptance` copied from that rec, and `rec_draft: null` (no new work).
- CONFIRMED-defect, an owning item covers it and is not underprioritised by the rule above (a covering
  tier item or Decision always counts as adequate) -> a `rejected_candidates[]` row naming the item in
  `decision_or_item_id`, built or not (`compensating_control` and `control_property_match` are `""`).
- not-a-defect -> a `rejected_candidates[]` row naming the compensating control (with
  `control_property_match`, Section 14) or the reason the loss is impossible, loud or self-healing
  (then `compensating_control`, `control_property_match` and `decision_or_item_id` are `""`).

Weighting: the incident's causes were a cap against real volume, sparse trigger delivery and short
retention (C1, C2, C6, C7). Give those premises at least the attention you give exit-code handling.

Several candidates may collapse into one finding when they share a root cause and a fix; list every
merged candidate id in that finding's `candidate_ids`. A candidate that holds several separate claims
may be split into sub-ids in listed order (K4a, K4b, ...); then place each sub-id instead of the parent.
Every K-id (or each of its sub-ids) appears in exactly one finding's `candidate_ids`, one
`rejected_candidates[].candidate` or one `migration_inputs[].candidate_ids`. A surface with no surviving
finding is a valid, expected outcome; so is a run with no finding outside the candidate list. You are expected to find defects that are not in this list; record
them with `candidate_ids: []`.

Candidates (neutral statements of observed behaviour; anchors in Section 10):
- K1 (S1) When the trailer range walk hits an API error, the range becomes `unresolved`, an `::error`
  annotation is printed, and the census command exits 0.
- K2 (S1) The trailer census keeps only ids the live reader returns; an id the reader does not return is
  not carried into the census entries.
- K3 (S1) Closure refusals (no acceptance verdict, closure artifact required, verdict refused, rec not
  found) print a marker or WARN and continue with exit 0, leaving the rec open.
- K4 (S1, S6) `last_green` and `deploy_gate` walk at most 50 first-parent commits and read one
  unpaginated `ci.yml` runs listing per commit alias.
- K5 (S2) The CI RCA job starts only for a watched run whose conclusion is `failure`; the watchdog lists
  only `status=failure` runs. A watched run that ends `cancelled` (including a job that hit its
  `timeout-minutes`) starts neither.
- K6 (S2) The watchdog counts a red as `unlinkable`, with no alarm, when no CI RCA run in its window
  links to it and at least one run in that window has the untitled display title `CI RCA`.
- K7 (S2) The CI RCA fallback logs and continues past a single failed filing.
- K8 (S2, S3) `ci-rca-watchdog.yml` and `security-detector-liveness.yml` are hourly GitHub crons not
  dispatched by the AWS scheduler (Section 11 measurements).
- K9 (S5) `persona-verdict.yml` has `cancel-in-progress: true`; its post and wake jobs run under
  `!cancelled()`, so a cancelled run posts no verdict check and no fault comment.
- K10 (S5) The placement re-run bot triggers only on `failure` (not `cancelled`), and every refusal
  exits 0.
- K11 (S5) The dual-run read-back skips a PR commit with no indexed run unless it is the tip; ceiling
  breaches set `validity.valid=false` while the command exits 0.
- K12 (S6) The approved-text lookup inspects at most 5 candidate runs (`CANDIDATE_RUNS`) before
  answering MISSING; a run still in progress can count as approved; a push event is SKIP with no lookup.
- K13 (S3) The scheduled-workflow dispatcher skips a dispatch when any run of the workflow was created in
  its skip window, whatever that run's event or outcome; its EventBridge targets set no retry policy or
  dead-letter queue; its not-fired alarms read the `TriggeredRules` metric.
- K14 (S4) Telemetry golden replay exits 0 when zero trees were replayed and only prints a failed alarm
  filing; the causal-chain check's alarm-filing failure does not change its exit code.
- K15 (S4) Telemetry verification counts `sessions_not_compared` (sessions beyond the per-tree cap)
  outside its coverage alarm.
- K16 (S7) Convergence-health's stuck-approval read returns `[]` on any exception; the capacity gauge
  records `skipped_read_failed` and exits 0 on a reader failure; budget ingest reads one page and prints
  a lossy-window warning when `total_count` exceeds it.
- K17 (S7) `notice_digest` treats a failed `git rev-list` as an empty commit list and prints "no
  notice-class changes", exit 0.
- K18 (S3) The security-detector probe reads alarm history with one `describe_alarm_history` call and no
  `NextToken` loop.
- K19 (S3, S4, S6, S7) Many workflows declare a fixed `concurrency` group with `cancel-in-progress:
  false` (for example telemetry-arrival, telemetry-causal-chain, security-detector-liveness and the
  deploy workflows). GitHub keeps at most one pending run per group and cancels an older pending run
  when a newer one queues.
- K20 (S1) Junit-routed recs held as `TRAILER-RANGE DEFERRED` wait for a later push run whose full tier
  covers their merge; that later run finds earlier merges by a first-parent walk bounded at 50 commits
  (`last_green`), and the census, verdict and junit-verdict artifacts keep 1 day.

## 3. READ FIRST -- DISAMBIGUATION TRAPS

- "skipped" has two meanings. Decision 250 clause 2 sanctions `skipped` as the non-pass outcome of a
  check whose denominator is EMPTY (`scripts/telemetry_verify/session_presence.py:272`). That is not
  the same as items skipped INSIDE a run that had items. Judge only the second as candidate loss.
- "dispatcher" names three things: the scheduled-workflow dispatcher Lambda (S3, in scope), the
  sensor-liveness cadence helper `scripts/convergence_health/sensor_liveness_dispatch.py`, and a disabled
  `scheduled_agent_dispatcher` rule in `terraform/personal/prod_lambdas.tf` (out of scope).
- "verdict" names S1's acceptance and junit verdicts (rec closure evidence) and S5's persona verdicts
  (LLM review results); they are unrelated.
- "deferred" has two meanings: `telemetry_send.py`'s `deferred` counter (context only) and
  `TRAILER-RANGE DEFERRED`, which holds junit-routed recs for a later covering run in S1.
- `ci-rca.yml` shows thousands of `skipped` runs: GitHub creates one run per completed watched
  workflow and the job's `if:` skips the non-failures. That volume is not loss by itself.
- A run conclusion of `cancelled` covers BOTH a concurrency cancel by a newer run AND a job that
  exceeded `timeout-minutes`. Check which one applies before judging.
- The run hold and push hold are PROSE procedures in `.claude/commands/implement.md` and
  `.claude/commands/plan.md` that an agent follows; `.claude/hooks/merge_gate.py` is the machine hook.
  Do not audit the prose holds' design (another workstream owns review-process rules); assess only
  whether any machine check notices when a hold is skipped (Q4).
- `persona-telemetry-send` is the incident pipeline. It is context only: do not file findings about it.
- Dispatched runs by `otl-workflow-dispatcher[bot]` count as cadence for the sensor-liveness sweep
  (`scripts/convergence_health/sensor_liveness_dispatch.py`); a workflow's `event=schedule` count alone
  undercounts its delivered ticks when the dispatcher also runs it.
- "Watched by CI RCA" means listed in `ci-rca.yml`'s `workflow_run.workflows` (lines 23-37), whose sole
  adjudication source is `config/ci_rca_taxonomy.yaml`'s `workflows:` map. A workflow absent from that
  list produces no CI RCA rec when it goes red. The list holds workflow display NAMES (the `name:` key,
  for example "CI", "Main Canary"), not file names; map them before judging coverage.
- "alarm" means one of exactly three things here: a CloudWatch alarm with an action, a GitHub issue the
  CI RCA watchdog opens or comments on, or a rec filed or updated through the ops portal. Anything else
  (annotations, step summaries, counters, log lines) is not an alarm.
- GitHub delivery rules that can drop a trigger without a failed run (verify against GitHub's
  documentation from your own knowledge; no web lookup is required): events raised with the default
  `GITHUB_TOKEN` start no new workflow run except `workflow_dispatch` and `repository_dispatch`;
  `workflow_run` chains stop after three levels; a `workflow_run` workflow runs from the default branch's
  copy of its file; a concurrency group holds at most one pending run (K19).

## 4. SCOPE

Scope rule (apply it; do not merely accept the seed list): a job is IN SCOPE if it consumes a set of
items produced elsewhere (runs, artifacts, PRs, recs, commits, alarms, ticks) and losing one of them is
invisible to whatever produced it. Per-event validators whose failure shows on the pull request that
triggered them are OUT of scope.

Seed surfaces (all built):
- S1 Rec closure on merge: `.github/workflows/ci.yml` jobs `trailer-census`, `trailer-acceptance-evaluate`,
  `trailer-junit-verdict`, `trailer-closure`; `scripts/ci/trailer_range.py`; `scripts/rec_trailer_acceptance.py`;
  `scripts/rec_trailer_acceptance_junit.py`; `scripts/ops_portal/ci_rca_lifecycle.py` `close_recs_from_trailer`;
  `.github/workflows/rec-autoclose.yml` (Decisions backfill).
- S2 CI RCA: `.github/workflows/ci-rca.yml`, `ci-rca-watchdog.yml`, `ci-rca-inactivity-sweep.yml`,
  `ci-rca-smoke.yml`; `scripts/ci_rca/` (dedup, fallback, filing, watchdog, inactivity_sweep). Include
  `main-canary.yml` here as a watched producer: judge whether its reds and timeouts reach CI RCA.
- S3 Watchers: `scripts/convergence_health/sensor_liveness.py` and `dispatch_integrity.py` (run by
  `convergence-health.yml`), `.github/workflows/security-detector-liveness.yml` with
  `scripts/ci/security_detector_probe.py`, and the scheduled-workflow dispatcher
  (`src/data/handlers/workflow_dispatcher_handler.py`, `config/lambda/scheduled_workflow_dispatcher/schedules.yaml`,
  `terraform/personal/scheduled_workflow_dispatch.tf`).
- S4 Telemetry checks: `telemetry-arrival.yml`, `telemetry-causal-chain.yml`, `telemetry-verification.yml`,
  `telemetry-golden-replay.yml` and their scripts under `scripts/telemetry_verify/` and `scripts/ducklake_smoke/`.
- S5 Persona verdict chain: `persona-verdict-trigger.yml`, `persona-verdict.yml`, `persona-verdict-override.yml`,
  `persona-placement-rerun.yml`; `scripts/personas/` (route, post_verdict, wake, resolve_pr,
  placement_rerun) and the dual-run read-back `scripts/personas/dual_run/` with
  `scripts/persona_contracts/findings_read.py`.
- S6 Gates and lookups: `scripts/ci/deploy_gate.py`, `scripts/ci/last_green.py`, `.github/workflows/deploy-gate.yml`
  and its callers; `scripts/roadmap/approved_text_github.py` with `approved-text-approval.yml`;
  `.claude/hooks/merge_gate.py` with `scripts/session/merge_checks.py`.
- S7 Other loops: convergence-health legs (`scripts/convergence_health/approvals.py`, `budget_ingest.py`,
  `scripts/ci/actions_capacity_gauge.py`), `notice-digest.yml` with `scripts/ci/notice_digest.py`,
  `backlog-health.yml`.

Rule-candidates you MUST screen and either admit (as S8, S9, ... with one line of reason) or exclude
(one entry in `meta.contract_notes`). The workflows with a schedule or `workflow_run` trigger outside the
seed surfaces, as listed at compose time (re-check with `grep -l "^\s*schedule:\|workflow_run:" .github/workflows/*.yml`):
codeql, cost-reconciliation, decision-census, dedup-probe, dependabot-stranded, derived-list-scan,
feedback-loop, ghas-probe, terraform-drift, terraform-apply-sandbox, persona-image-publish,
deploy-ducklake-lambdas, deploy-prod-lambdas, deploy-telemetry-content. Also the AWS EventBridge-scheduled
Lambdas declared in `terraform/personal/` (`ducklake_maintenance*.tf`, `ducklake_catalog_dr.tf`) and
`terraform/bootstrap/platform_security_heartbeat_canary.tf` (a rule that is declared disabled is out), and
the event-driven AWS consumer `aws_s3_bucket_notification.data_lake_prod_triggers`
(`terraform/personal/prod_lambdas.tf:292`), which invokes the findings-processor Lambda on S3 object
creation. Push-triggered consumers such as `rec-autoclose.yml` are already in S1. Record each exclusion
in `meta.contract_notes` with the prefix `scope:`; list qualifying surfaces beyond the cap of 4 as one Q8
`answers[]` entry whose `question` is "Which further pipelines qualify under the scope rule?".
Admit at most 4 extra surfaces; if more qualify, admit the 4 with the most consequential lost unit.

Out of scope (one line each): the persona telemetry send pipeline (context only); review-process rules
for planning, critique and code review (a separate workstream started on 2026-12-03 after the same
incident; it has no rec id yet); Terraform plan/apply guard logic beyond its scheduling; per-PR
validators (`scripts.validate`, the `--pre` tier); cost amounts; any live AWS read (judge AWS-side
behaviour from the Terraform and handler code only).

Vocabulary:
- unit of work: the smallest item a pipeline is meant to handle once (one run, one artifact, one rec,
  one tick).
- loud: within the pipeline's SLA, the loss raises an alarm (Section 3), posts a fault comment, or turns
  red a run that something reads: a run of a workflow CI RCA watches (Section 3), or a red that persists
  until the sensor-liveness sweep files `loop_liveness_stale` (it files when a scheduled workflow has no
  successful scheduled run within clamp(2 x period, 24 h, 45 d); a single red tick followed by a green
  one files nothing). `config/ci_rca_taxonomy.yaml` excludes several scheduled workflows from CI RCA on
  exactly that ground (for example its `ci-rca-watchdog` row at line 271). A red on a workflow nobody
  reads, a log line, `::warning`, `::notice`, an `::error` annotation on a green run, step-summary text
  or a counter in green output is NOT loud.
- pipeline SLA: when an `arrival_expectations` entry in `docs/contracts/data-modeling-standard.yaml`
  names the pipeline as its enforcing check, that entry's latency; otherwise 24 hours for an
  event-triggered pipeline and max(2 x intended trigger period, 24 hours) for a scheduled one (the same
  floor the sensor-liveness sweep uses). A pipeline with several triggers uses its shortest period.
- independent count: a denominator produced outside the pipeline (for example GitHub's own run listing,
  git history on main, a proxy log) against which the pipeline's output can be reconciled.
- substrate: the trigger mechanism (GitHub cron, `workflow_run` event, push event, AWS EventBridge rule,
  interactive session).

Trust nothing quoted here: obtain every file, line and size by reading the file yourself; record any
anchor that does not resolve in `meta.stale_anchors` and downgrade what depends on it to HYPOTHESIS. The
dated measurements in Section 11 are the one exception: cite them as `evidence_kind: static` facts, and
re-measure (within the Section 11 budget) only those a finding's severity rests on.

## 5. SETUP

Run these first. NEVER abort on a failure -- take the named degraded path.

`meta.contract_notes` is one string of entries separated by `; `, each prefixed with its source (for
example `setup-2: preflight failed: <error class>`).

0. Hook canary (repo rule, AGENTS.md; applies only when you are a top-level interactive session, not a
   subagent, CI job or scheduled agent; if you cannot tell, apply it): if your opening context has no
   `[hook_canary]` line from this
   repo's hooks, say "repo hooks not loaded" as your first status, write nothing, and end the turn.
   This is the one sanctioned stop in this prompt.
1. Record your current branch first: `git branch --show-current` (call it HARNESS_BRANCH; Section 16
   may need it). Then `git fetch origin main` and `git rev-parse --short origin/main`. This sha IS the
   audited tree; use it in the deliverable filenames, the branch name and `meta.audited_commit`. Then
   `git switch -c audit/background-pipeline-silent-loss-<sha> origin/main`. IF that branch exists
   locally or on the remote (`git ls-remote --heads origin <name>`), append `-r2` (then `-r3`, ...) to
   the branch name only. IF fetch fails: use `git rev-parse --short HEAD`, branch off `HEAD`, and record
   "base is local HEAD" in `meta.contract_notes`. IF the switch itself fails: end the turn with a
   final message naming the error (a second sanctioned stop).
2. `bin/venv-python -m scripts.session.preflight --roadmap-detail full` (writes gitignored
   `logs/.preflight-report.json`; recommendations have NO local cache in this repo). IF it fails: record
   the error in `meta.contract_notes` and continue.
3. Rec dedup probe, whatever step 2 did:
   `bin/venv-python -m scripts.recs_related .github/workflows/ci-rca.yml --terms "ci-rca cancelled" --table`.
   IF it fails: do NOT abort -- set `meta.degraded_dedup = true`; on every finding set
   `confidence: HYPOTHESIS` and `roadmap_crossref.dedup_hit_count: null`; dedup against
   `docs/ROADMAP-PLATFORM.yaml`, `docs/DECISIONS.md` and the prior-coverage table in Section 13 only;
   proceed.
4. GitHub API probe (counts as 1 of the Section 11 budget):
   `gh api repos/otl-labs/ontheloop/actions/workflows/ci.yml/runs?per_page=1 --jq .total_count`. IF `gh`
   fails but a GitHub MCP tool that lists workflow runs is available, use that tool for the empirical pass
   instead. IF neither works: set `meta.api_unavailable = true`, skip your own empirical pass, rely on the
   Section 11 composer measurements as `evidence_kind: static`, and set `confidence: HYPOTHESIS` on every
   finding whose severity rests on a count those measurements do not give. IF the API fails or rate-limits
   part-way through the pass: stop the pass, record it in `meta.contract_notes`, and treat the unmeasured
   items the same way.

Repo-wide `validate` is advisory outside CI; running it is optional and never a gate (Section 16).

## 6. NORTH STAR

These are bars you judge each surface against, not absolutes to pattern-match. Argue each rating.
- NS1 Loud loss: every path that drops, defers, caps, skips, cancels or expires a unit of work ends
  loud, or carries a written, testable argument that the unit is re-derived later before its source
  expires (Decision 250 clause 2's spirit: a check never passes with nothing judged).
- NS2 Measured externals with headroom: every premise about an external system (cron delivery, artifact
  and log retention, API page sizes and listing windows, index lag, rate limits, job timeouts, volume)
  rests on a dated measurement and has headroom of at least about 3x against it, or self-monitors.
- NS3 Conservation: a pipeline that moves or counts things reconciles its output against an independent
  count and goes red on a gap (Decision 250 clause 1 for warehouse tables; the question here is
  whether non-table pipelines need the same).
- NS4 Fail-closed guards: a gate, hold or lookup that cannot read its input says so loudly and does not
  proceed as if it had passed, unless a documented decision accepts the fail-open.
- NS5 Watched on a separate substrate: each pipeline's own non-run or failure is detected by something
  that does not share its trigger mechanism (Decision 250 clause 3).
- NS6 Tests pin the loss path: a test fails if a loss path silently turns green (the counterfactual
  "would this test pass if the path went silent?").
- NS7 Bounds self-report: a cap hit, a backlog, a deferral age or a cancel count is emitted as a
  number that can alarm, so a one-off measurement does not go stale unseen.

## 7. THE QUESTIONS

Answer each in `question_answers` with its pinned verdict enum and finding-id basis.
Aggregation rule: where a question has `per_surface` or `per_guard` values, its top-level verdict is the
WORST value present, in the enum's listed order from worst to best (Q1-Q5 below list worst first;
`n/a` is ignored unless every value is `n/a`).
- Q1 Loss paths. Per surface: does every drop, defer, cap, skip, cancel and expiry path end loud? Verdict
  (worst first): `silent` (the surface has at least one finding of class C1-C7) | `partially-silent` (no
  such finding, but at least one silent path was rejected as self-healing or beyond 10x headroom) |
  `loud` | `n/a` (no unit of work).
- Q2 External figures. Per surface: are its timing and volume premises measured and still holding
  against current Actions history? Rate the surface by its worst premise; a premise you could not check
  (API unavailable) is `assumed-holds` with the finding or note marked HYPOTHESIS. Verdict (worst first): `assumed-broken` (never measured, and wrong) |
  `measured-broken` (measured once, now stale and wrong) | `assumed-holds` | `measured-holds` | `n/a`
  (no external timing or volume premise).
- Q3 Conservation. Per surface: does it reconcile against an independent count with a red on a gap?
  Verdict (worst first): `absent` | `partial` | `enforced` | `n/a` (no countable input).
- Q4 Fail-open guards. Does each guard fail closed when blind? The guards are: the deploy gate
  (`deploy_gate.py` with `last_green.py`), the approved-text lookup, the `merge_gate.py` hook, the persona
  route's existing-verdict check (`route.py`), the trailer-range covering check (`trailer_range.py`), the
  dispatcher's skip window, the dual-run validity ceilings, plus any guard in a surface you admit. Also
  answer, in Q4's `prose`, whether any machine check notices when a prose run or push hold was skipped.
  Verdict per guard (worst first): `undocumented-fail-open` | `documented-fail-open` (the fail-open is
  named, with its reason, in a Decision clause, a `docs/contracts/` row, or a code comment that cites a
  Decision or rec) | `fail-closed` | `n/a`.
- Q5 Watched. Per surface: is its own non-run or failure loud on a different substrate? Verdict (worst
  first): `unwatched` | `partial` | `watched` | `n/a` (an interactive hook or procedure with no trigger
  of its own).
- Q6 The scheduler move. rec-5113 and rec-5971 move scheduled workflows onto the AWS EventBridge
  dispatcher. For every finding set `migration` to `survives`, `fixed-by-migration` or
  `worsened-by-migration` (the move widens it, for example by routing more workflows through a path the
  finding names). Verdict: `most-survive` (at least two thirds of findings are `survives` or
  `worsened-by-migration`) | `most-fixed` (at least two thirds are `fixed-by-migration`) | `about-half`
  (otherwise) | `n/a` (zero findings). Name every `worsened-by-migration` finding in the prose.
- Q7 Decision 250 reach. Decision 250 requires arrival expectations for warehouse TABLES only. The persona
  telemetry sweep sends rows for `telemetry_sessions`, `telemetry_observations` and `telemetry_agents`
  (`scripts/personas/telemetry_send.py` imports their column sets). Read those three tables'
  `arrival_expectations` entries and say why none of them caught the persona telemetry gap; then say
  whether a lighter declaration should extend to non-table pipelines, or per-pipeline reconciliation is
  enough. The verdict rates the CURRENT arrival-expectation regime as a defence against silent loss in
  background pipelines: `insufficient` (it would miss this class in most in-scope surfaces) | `partial`
  (it would catch it in some) | `sufficient` (it would catch it in most).
- Q8 Questions the requester did not think to ask. Answer these seeds AND add at least two of your own:
  (a) Does an alarm get seen? A rec filed into the open rec backlog (the preflight report's
  `open_recommendations`; 2,593 open on 2026-12-03 if preflight fails), the CI RCA watchdog's labelled
  issue, and the CloudWatch alarm actions in `terraform/personal/scheduled_workflow_dispatch.tf`: is any
  of them itself a silent sink? (Answer here only; keep Section 4's definition of loud when judging
  findings.) (f) Per surface, how long would a loss of one unit, and a loss of most units, go unseen
  under today's signals? Record it in `per_surface_assessment.time_to_detect`.
  (b) Does the CI RCA inactivity sweep's auto-close of quiet ci_rca recs lose live problems? (c) Is there
  one place that lists every background pipeline with its expected volume and cadence, and should there
  be? (d) Which surfaces would a doubling of persona-verdict volume push past a cap first? (e) Which
  artefact a pipeline's plan already produces (its verification plan, its acceptance test, or a contract
  row) could carry a measured-volume and cadence premise so that a later check can see it go stale?
  Answer only that; the review rules themselves are out of scope.

## 8. RUBRIC

Rate every surface on every dimension: `strong | adequate | weak | absent | n/a`. `n/a` is correct and
costless where a dimension does not structurally apply; never manufacture a rating or a finding to fill
a cell.
- VD1 Loud loss (NS1; Q1).
- VD2 Measured externals with headroom (NS2; Q2).
- VD3 Independent reconciliation (NS3; Q3, Q7).
- VD4 Fail-closed when blind (NS4; Q4).
- VD5 Watched on a separate substrate (NS5; Q5, Q6).
- VD6 Loss paths pinned by tests (NS6; Q1, DD-C).
- VD7 Bounds self-report (NS7; Q2, Q8).

## 9. DEEP-DIVES

- DD-A (Q1, Q3) Trace one unit end to end in S1: a rec named by a `Resolves:` trailer of a squash commit
  on main, from the push run through census, evaluate, junit verdict and closure. At each hop name what
  happens if that hop's artifact is missing, its API read fails, or its run is cancelled or never
  starts, and whether any later hop or other job turns that red.
- DD-B (Q1, Q5) Trace one red main run of a watched workflow into CI RCA: trigger condition, dedup,
  agent, fallback, mark, and the watchdog. Then trace a `main-canary.yml` run that ended `cancelled`
  (Section 11 gives a sample run id; determine whether it was a timeout or a concurrency cancel)
  through the same path.
- DD-C (Q1, VD6) For each finding, apply the counterfactual to the tests named in Section 10: would the
  test still pass if the loss path went silent? Record the answer in the finding's
  `compensating_controls_considered`.
- DD-D (Q2, Q6) Cadence: for every scheduled surface, compare the worst measured gap between delivered
  runs (Section 11 gives it per workflow; do not re-measure it) with the lifetime of whatever the surface
  reads (artifact `retention-days`, listing windows, lookback hours). Name each pair where the worst gap
  exceeds the source lifetime or the surface's SLA. For a scheduled surface Section 11 gives no gap for,
  use its intended period, write "gap not measured" in the rubric note, and mark dependent findings
  HYPOTHESIS unless you measure it within the Section 11 budget.

## 10. GROUNDING MAP

This map spends your cognition on judgment, not grep. Every anchor was read on the composing tree;
verify each before relying on it and record any that do not resolve in `meta.stale_anchors`.

S1 Rec closure
- `scripts/ci/trailer_range.py:47-48` returns `range_status: unresolved` with no merges on `GateError`;
  `:87-88` prints `::error title=trailer-range` for that status; `scripts/rec_trailer_acceptance.py:338`
  the census command returns 0.
- `scripts/rec_trailer_acceptance.py:130-133` appends a live row only when `rec_by_id` returns one.
- `scripts/ops_portal/ci_rca_lifecycle.py:464-470` merge-leg refusal returns 0 with recs open;
  `:480-481` already closed, skip; `:486` continue; `:500-512` `ClosureArtifactRequired`,
  `AcceptanceVerdictRefused`, `RecNotFound` each print and continue; `:515` any other exception sets
  exit 1; `:525` fixed_by_sha stamp failure is WARN only.
- `.github/workflows/ci.yml` census, verdict and junit-verdict artifacts use `retention-days: 1`.
- `scripts/ci/last_green.py:43-45` one `ci.yml/runs?head_sha&event&branch=main` read per alias, no
  per_page; `:77`, `:109` `limit=50`.
- Tests: `tests/ci/test_trailer_range.py`, `tests/ci_rca/test_close_recs_from_trailer.py`,
  `tests/test_rec_trailer_acceptance.py`, `tests/test_rec_trailer_acceptance_junit.py`.

S2 CI RCA
- `.github/workflows/ci-rca.yml:23-37` watched workflows; `:66` the `rca` job's `if:` requires
  `conclusion == 'failure'` for workflow_run events.
- `.github/workflows/ci-rca.yml:400-416` per-category dedup reads `commits/<sha>/statuses` (default
  page) with `2>/dev/null | head -1`.
- `scripts/ci_rca/fallback.py:377-381` a raised filing logs `::error` and continues.
- `scripts/ci_rca/watchdog.py:177` lists `status: failure` runs on main; `:201-205` `unlinkable` counter;
  `:360-367` returns 0 after printing alarm lines (alarms go to a labelled issue).
- `scripts/ops_portal/ci_rca_lifecycle.py:60-61` inactivity window 30 days, minimum age 14 days.
- Tests: `tests/test_ci_rca_watchdog.py`, `tests/test_ci_rca_fallback.py`, `tests/test_ci_rca_dedup.py`.

S3 Watchers
- `scripts/convergence_health/sensor_liveness.py:83` 45-day ceiling; `:175` threshold
  clamp(2 x period, 24h, 45d); `:212` `event=schedule ... per_page=1` read.
- `src/data/handlers/workflow_dispatcher_handler.py:115-119` any run created in the skip window returns
  `skipped`.
- `terraform/personal/scheduled_workflow_dispatch.tf:109-114` an `aws_cloudwatch_event_target` with no
  `retry_policy` or `dead_letter_config` block; `:205`, `:229`, `:253` alarms on `TriggeredRules`.
- `config/lambda/scheduled_workflow_dispatcher/schedules.yaml` rows: terraform-drift, convergence-health,
  main-canary only.
- `scripts/ci/security_detector_probe.py:126-131` one `describe_alarm_history` call per alarm.

S4 Telemetry checks
- `scripts/telemetry_verify/session_presence.py:98` exit 0 for `green` or `skipped`; `:272` skipped status.
- `scripts/ducklake_smoke/lambda_telemetry_causal_chain.py:323-337` alarm filing failure returns
  "failed" and never changes the exit code (docstring at `:324`).
- `scripts/ducklake_smoke/lambda_telemetry_golden_gates.py:367-368` filing exception printed as
  `GOLDEN_ALARMS_FAILED`; `:428` `--assert-zero-mismatches` flag.
- `scripts/telemetry_verify/monitor.py:325-333` sessions beyond the per-tree cap counted as
  `not_compared`.
- `docs/contracts/data-modeling-standard.yaml` `arrival_expectations` (line 488 onward): one enforced
  table (`telemetry_sessions`), five residual (owners rec-4950, rec-4951, rec-4952, rec-4953), six waived.

S5 Persona verdict chain
- `.github/workflows/persona-verdict.yml:21-23` concurrency with `cancel-in-progress: true`; `:457` and
  `:547` post and wake jobs `if: ${{ !cancelled() }}`; artifacts `retention-days: 1`.
- `scripts/personas/route.py:253-268` existing-verdict read up to 10 pages, then returns False;
  `:324-326` a cancelled CI upstream routes nothing.
- `scripts/personas/post_verdict.py:426-427` an unresolved PR posts nothing.
- `.github/workflows/persona-placement-rerun.yml:20` job `if:` requires `conclusion == 'failure'` and
  `run_attempt < 3`; `scripts/personas/placement_rerun.py:203-205` a refusal prints and returns 0.
- `scripts/personas/dual_run/__main__.py:164-165` a commit with no indexed run is skipped unless it is the
  tip; `scripts/personas/dual_run/count.py:195-206` ceilings feed `validity.valid`.
- Tests: `tests/personas/test_placement_rerun.py`, `tests/personas/test_route.py`,
  `tests/personas/test_post_verdict.py`, `tests/personas/test_wake.py`, `tests/personas/test_dual_run.py`.

S6 Gates and lookups
- `scripts/ci/deploy_gate.py:124`, `:130` `limit=50` first-parent walk; `:134-135` one unpaginated
  `ci.yml` runs read per alias; `:337-339` `no_green_in_window` prints `::notice` and does not deploy;
  `:345-347` `GateError` fails closed with exit 2.
- `scripts/roadmap/approved_text_github.py:40-42` `RUN_PAGES=10`, `PULL_PAGES=3`, `CANDIDATE_RUNS=5`;
  `:133-135` a run "cannot hold approval" only when waiting or completed-not-success; `:196-199` MISSING
  after `CANDIDATE_RUNS`, UNVERIFIED on `GitHubError`.
- `.claude/hooks/merge_gate.py` and `scripts/session/merge_checks.py` (read both; recon found that a
  `total_count` above the runs listed reads as unavailable and every denial exits 2).

S7 Other loops
- `scripts/convergence_health/approvals.py:108-110` returns `[]` when the read raises.
- `scripts/ci/actions_capacity_gauge.py:453` `skipped_read_failed` action.
- `scripts/convergence_health/budget_ingest.py:277-280` lossy-window message when `total_count` exceeds
  one page.
- `scripts/ci/notice_digest.py:35-37` `_git` returns None on failure; `:44-47` `None` becomes an empty
  list; `:216-218` empty list prints "no notice-class changes" and returns 0.

Governing decisions: Decision 250 (arrival expectations; `docs/DECISIONS.md` header at line 3596),
Decision 267 (AWS clock dispatcher), Decision 226 (red-main recovery, forward-fix), Decision 55 and 83
(fail-open of the PR-gate creds chain in `ci.yml`).

## 11. EMPIRICAL PASS

Composer measurements (dated 2026-12-03, window 2026-11-26 17:42Z to 2026-12-03 ~17:45Z, Actions API
`total_count` reads; re-measure if you can, otherwise cite these as `evidence_kind: static`):
- Scheduled ticks delivered (`event=schedule`) vs intended over 7 days: ci-rca-watchdog 15 of 168;
  security-detector-liveness 15 of 168; persona-telemetry-send 8 of 168 (plus 4 dispatched);
  telemetry-causal-chain 11 of 28; telemetry-arrival 11 of 14 (it also runs on CI completion); daily
  crons (telemetry-verification, telemetry-golden-replay, feedback-loop, decision-census) 6 of 7;
  weekly crons 1 of 1. Dispatcher-backed: convergence-health 16 scheduled plus 162 dispatched;
  terraform-drift 15 plus 166; main-canary 14 plus 56.
- main-canary runs on main: 19 ended `cancelled`, 1 `failure`. Sample run 46999682720: job `canary`
  started 00:00:55Z, completed 01:01:11Z, conclusion `cancelled`, against `timeout-minutes: 60`.
- Watched workflows on main, 7 days: CI 3 failure, 2 cancelled; persona-image-publish 1 and 1;
  persona-telemetry-send 2 failure; ci-rca-smoke 1 cancelled; others 0.
- persona-verdict.yml: 1,326 runs; 180 cancelled, 121 failure, 995 success. persona-placement-rerun.yml
  ran 968 times. approved-text-approval.yml ran 51 times.
- Worst and median gap between delivered runs (scheduled plus dispatched), 7 days: ci-rca-watchdog
  20.1 h / 9.3 h; security-detector-liveness 21.7 / 9.3; persona-telemetry-send 24.6 / 8.2;
  telemetry-causal-chain 28.9 / 12.9; telemetry-arrival (schedule only) 32.8 / 12.8;
  telemetry-verification 31.7 / 25.0; telemetry-golden-replay 31.6 / 25.0; feedback-loop 31.7 / 24.9;
  decision-census 31.6 / 25.1; dispatcher-backed convergence-health 9.8 / 1.0, terraform-drift 9.7 / 1.0,
  main-canary 3.0 / 3.0.
- Open rec rec-5989 (filed by the sensor-liveness sweep) records that ci-rca-watchdog.yml had no
  successful scheduled run within its 24 h threshold.
- `Resolves:` trailers on main's first-parent history in 7 days named 99 distinct recs; at
  measurement 96 were closed and 3 open.
- `cancel-in-progress: true` appears in ci.yml, persona-verdict.yml, terraform-github-plan.yml and
  terraform-plan-trusted.yml.

Your own pass (skip it when `meta.api_unavailable`): at most 40 GitHub API calls and at most 5 job-log
downloads in total -- do NOT exceed. Each HTTP request counts once (each page of a paginated read is one
call; a GitHub MCP tool call counts the same); job-log downloads count only against their own cap of 5;
git commands, rec reader calls and the Section 16 push and PR call do not count. Section 11's per-workflow gaps are not to be
re-measured (DD-D); any other composer figure is re-measured only when a finding's severity rests on it. Prefer `total_count` reads with `per_page=1`. A filtered run
listing (`head_sha`, `event`, `created`, `status`) can lag GitHub's index by 10 or more minutes, so
keep window edges at least one hour old. Spend the budget on: (1) one in/out count per surface where an
independent count exists (for example main reds of watched workflows vs CI RCA runs that ran the agent;
trailer-named recs vs closed recs); (2) the cause of the main-canary cancels; (3) whichever finding's
severity turns on a number you do not have. For each sample, apply the counterfactual: "if this path
had dropped one more unit, would any signal have gone red within the pipeline's SLA?" Tag each finding
`evidence_kind: observed` (you measured it) or `static` (code reading only). At equal severity, observed
findings rank above static ones.

## 12. METHOD

- P1 Read Sections 1-4 and 13; screen the rule-candidates (Section 4) and fix the surface list.
- P2 Trace every candidate and every loss path you find, surface by surface; run DD-A and DD-B.
- P3 Empirical pass (Section 11) and DD-D.
- P4 DD-C counterfactual on tests; rate VD1-VD7 per surface.
- P5 Dedup every finding (Section 13); write its rec draft.
- P6 Answer Q1-Q8; compute severity per finding, then maturity per surface; write the summary LAST.

## 13. DEDUP DISCIPLINE

Before keeping any finding, search the ownership surfaces: open recs
(`bin/venv-python -m scripts.recs_related <files...> --terms "<terms>" --table`, paging with
`--exclude <comma-joined ids from next_exclude>`, at most 3 pages per finding), `docs/ROADMAP-PLATFORM.yaml`
(`tier_items[]`, `candidate_decisions[]`; use a `yaml.safe_load` projection, not a full read) and
`docs/DECISIONS.md` headers. To read a rec in full use
`bin/venv-python -c "from src.common.ducklake_reader_client import fetch_recs_by_ids, make_reader; print(fetch_recs_by_ids(make_reader(), ['rec-NNNN']))"`
with `PYTHONPATH=.` (at most 50 ids per call). Record `dedup_search_terms` and `dedup_hit_count` (owning
hits only; raw totals in `roadmap_crossref.note`). A hit is an OWNING ITEM as Section 2 defines it (its
scope names the same pipeline and defect), not merely a near match; Section 2 then decides, from whether
it COVERS the defect and its priority, between `planned-insufficient`, `planned-unbuilt` and a
`rejected_candidates` row. A hit is never a fresh discovery. A `novel` finding without a recorded
negative search is HYPOTHESIS. IF the rec reader fails part-way: record it in `meta.contract_notes`, set
`meta.degraded_dedup = true`, and treat the remaining findings as Section 5 step 3's degraded path.

Prior coverage (verify each; do not re-file what is fully covered):
- rec-5984, rec-5985, rec-5986: persona telemetry send loss, cancelled-run telemetry, daily
  proxy-vs-telemetry reconciliation.
- rec-5113, rec-5971: move every scheduled workflow onto the dispatcher (the cadence fix).
- rec-5978: filtered Actions run-listing readers and GitHub index lag (names dual_run, deploy_gate,
  last_green, approved-text lookup and sensor liveness reads).
- rec-5976, rec-5977: run hold fail-open on a null CI time; hold fixture tests.
- rec-4734, rec-4693: cost-reconciliation never runs; its telemetry leg stub.
- rec-4950, rec-4951, rec-4952, rec-4953: Decision 250 residual arrival checks (telemetry observations
  and transcripts, telemetry agents, ops_recommendations, ops_decisions).
- rec-4179: CI RCA when a watched run's failing jobs never got a runner (cancelled jobs).
- rec-5989: sensor-liveness alarm that ci-rca-watchdog.yml has not succeeded within its threshold.

Each finding sets `prior_coverage` exactly as Section 2 assigns it: `new`, `extends:<item id>` or
`underprioritised:<rec id>`.

DO NOT FLAG (deliberate constraints; you may assess how they are implemented, never whether they should
exist):
- GitHub's best-effort cron delivery itself (Decision 267 moved three hourly loops to an AWS clock;
  rec-5113/rec-5971 own moving the rest). A consequential loss it
  causes is still recorded, as Section 2's `fixed-by-migration` row says; set `migration` on every
  finding.
- Arrival checks are never merge gates, required checks or part of the fast or full tier (Decision 250
  clause 4).
- The PR-gate credentials chain in `ci.yml` fails open by design (comment at `ci.yml:484-494`;
  Decisions 55, 83).
- Forward-fix only; no auto-revert of terraform or deploy commits (Decision 226).
- `skipped` for an empty denominator (Decision 250 clause 2).
- Persona telemetry send (context only).
- The design of the prose run and push holds (the review-process workstream of Section 4; rec-5976 and
  rec-5977 own their known gaps; Q4 asks only about machine detection).

## 14. OUTPUT

Write `audits/background-pipeline-silent-loss-<sha>.yaml`:

```
audit:
  meta: {audited_commit: <sha>, base_branch: main, model: <your self-reported name>,
         methodology_version: 1, scope_surfaces: [S1, S2, S3, S4, S5, S6, S7, <admitted S8..>],
         degraded_dedup: false, api_unavailable: false, contract_notes: "", stale_anchors: []}
  admitted_surfaces: [{id: S8, pipeline: "", reason: ""}]
  migration_inputs:      # cron-caused losses the scheduler move removes (Section 2); not findings
    - {candidate_ids: [], surface: "", lost_unit: "", evidence: "file:line", note: ""}
  question_answers:
    - {q: Q1, verdict: silent|partially-silent|loud|n/a, per_surface: {S1: <enum>, ...}, basis: [<ids>], prose: ""}
    - {q: Q2, verdict: assumed-broken|measured-broken|assumed-holds|measured-holds|n/a, per_surface: {S1: <enum>, ...}, basis: [], prose: ""}
    - {q: Q3, verdict: absent|partial|enforced|n/a, per_surface: {S1: <enum>, ...}, basis: [], prose: ""}
    - {q: Q4, verdict: undocumented-fail-open|documented-fail-open|fail-closed|n/a,
       per_guard: [{guard: "", verdict: <enum>, evidence: ""}], basis: [], prose: ""}
    - {q: Q5, verdict: unwatched|partial|watched|n/a, per_surface: {S1: <enum>, ...}, basis: [], prose: ""}
    - {q: Q6, verdict: most-survive|about-half|most-fixed|n/a, basis: [], prose: ""}
    - {q: Q7, verdict: insufficient|partial|sufficient, basis: [], prose: ""}
    - {q: Q8, answers: [{question: "", answer: "", basis: []}]}
  per_surface_assessment:
    - {surface: S1, maturity: frontier|strong|solid|nascent, strengths: "", top_gaps: [<finding ids>],
       time_to_detect: {one_unit: "", most_units: ""}}
  rubric_ratings:
    - {surface: S1, dimension: VD1, rating: strong|adequate|weak|absent|n/a, evidence: "file:line, or n/a", note: ""}
  findings:
    - id: SL-01
      surface: S1            # or shared, with affected_surfaces
      affected_surfaces: []
      candidate_ids: [K1]
      defect_class: C1|C2|C3|C4|C5|C6|C7|C8   # the class the proposed change addresses; name others in gap
      question: Q1           # primary question
      dimension: VD1
      title: ""
      lost_unit: ""          # what is lost, e.g. "a rec closure"
      evidence: "file:line"
      evidence_kind: static|observed
      current_behavior: ""
      ideal_behavior: ""
      gap: ""
      compensating_controls_considered: ""
      change_type: add|rescope|enforce|unify|persist|clarify|retune_gate|reprioritise
      proposed_change: ""
      acceptance: ""         # tests/<path>.py::test_<name>: a NEW test the fix would add; argue in one clause why it fails today (you write no tests)
      severity: critical|high|medium|low
      severity_rationale: ""
      confidence: CONFIRMED|HYPOTHESIS
      migration: survives|fixed-by-migration|worsened-by-migration
      prior_coverage: new|extends:<item id>|underprioritised:<rec id>
      roadmap_crossref: {classification: novel|planned-insufficient|planned-unbuilt, item_ids: [],
                         dedup_search_terms: [], dedup_hit_count: 0, note: ""}
      related_rec_ids: []    # nearest recs your searches returned, for ownership routing
      effort: XS|S|M|L       # XS < 1 h, S < half a day, M < 2 days, L longer
      depends_on: []         # finding ids only
      rec_draft: {title: "", priority: Critical|High|Medium|Low, context: ""}   # priority = severity (critical->Critical ...); null per Section 2
  rejected_candidates:
    - {candidate: K2, why_dismissed: "", compensating_control: "", control_property_match: "",
       decision_or_item_id: ""}
  summary: {total_findings: 0, novel_count: 0, planned_insufficient_count: 0, planned_unbuilt_count: 0,
            top_improvements: [<finding ids>], highest_leverage_change: <finding id>,
            maturity: {S1: <value>, ...}}
```

Defect classes (`defect_class`): C1 bounded intake without a red (what happens to item N+1 when a cap,
page bound or time budget is hit); C2 expiry race (source lifetime shorter than the worst measured
consumer gap); C3 benign-outcome counter that grows while exit stays 0; C4 swallowed failure
(`continue-on-error`, `|| true`, `2>/dev/null`, bare `except` with no later red); C5 cancellation or
overlap loss (a cancelled or queued-over run whose unit nothing re-derives); C6 assumed or stale external
figure; C7 trigger non-delivery (the cron or `workflow_run` never fires, or the watcher shares the
watched's substrate); C8 fail-open guard.

change_type meanings: add (a new check, alarm or reconciliation); rescope (change what an existing job
covers); enforce (turn a counted or logged path red); unify (merge duplicate paths); persist (keep or
carry a unit or cursor so it is not lost); clarify (document an accepted residual); retune_gate (change a
cap, window, timeout or threshold); reprioritise (change an owning rec's priority or order, Section 2).

Invariants:
- COUNTING INVARIANT: `findings[]` is the SOLE enumerated list. `total_findings = len(findings) =
  novel_count + planned_insufficient_count + planned_unbuilt_count`. Candidates fully covered at an
  adequate priority (Section 2) live in `rejected_candidates`, never in findings. `rubric_ratings` and `question_answers` are systems of record
  referenced FROM findings, never re-counted. `top_improvements` and `highest_leverage_change` MUST be
  finding ids.
- One finding per root cause and fix, not per call site: several call sites sharing one fix are one
  finding with several evidence anchors (separate them with `; `).
- `control_property_match` is REQUIRED whenever a compensating control is the reason for dismissal: name
  the property the control exercises, where it operates (file:line or mechanism), and why it would
  FAIL if the defect were real.
- CONFIRMED requires the behaviour traced to file:line or an observed sample; anything less is HYPOTHESIS.
- Threshold: a finding needs loss that is silent AND consequential -- a concrete loss path, no existing
  signal that goes red, and a lost unit that matters (a rec not filed or not closed, a gate or lookup
  reading stale state, a detector blind, a calibration count wrong). By headroom: a path reachable under
  measured conditions or within about 3x of them may take any severity; a path that needs between about
  3x and 10x of measured conditions is a finding of at most `medium`; a path that needs more than about
  10x, or is self-healing, or is already loud, is a `rejected_candidates` row (or, if not a candidate, one
  line in the surface's `strengths`). The headroom tiers apply to volume- and timing-driven paths; for a
  path triggered by an API or git failure, judge likelihood from the observed failure rate if you have one
  and say so in `severity_rationale`.
- Every id in `top_improvements`, `highest_leverage_change`, `basis` and `top_gaps` exists in `findings[]`;
  with zero findings they are `[]` and `highest_leverage_change: null`.
- Degraded dedup (Section 5 step 3) overrides the CONFIRMED rule: every finding is HYPOTHESIS and
  `dedup_hit_count` is `null`.
- `rec_draft.context` is plain prose of at most 120 words: the problem, the evidence (anchor and any
  observed count), the fix direction. No account ids, hostnames, ARNs or secrets.

Write the companion `audits/background-pipeline-silent-loss-<sha>.md`, at most 1500 words: the outcome
in two sentences, then the findings ranked by severity with one line each, the answers to Q1-Q8 in one
or two sentences each, what survives or worsens with the scheduler move, and a "could not verify"
section that states every `meta` flag set to true, every `stale_anchors` entry, every
`meta.contract_notes` entry and every HYPOTHESIS finding.

## 15. SEVERITY + MATURITY

Assign severity AFTER judgment, by consequence (not by C1-C8), never inherited from this prompt's framing:
- critical: a silent loss produces a wrong-but-trusted state that something downstream acts on (a rec
  closed or never filed while the problem persists, a deploy or merge gate passing on stale state, a
  security detector blind with its liveness green), with no signal anywhere.
- high: silent loss of a consequential unit, AND the compensating controls you judged insufficient.
- medium: loss that is loud but late, narrow, or bounded within headroom, with a clear fix; or a missing
  self-report of a bound.
- low: clarity, naming or a missing test pin on an otherwise loud path.

Compensating controls must PROPERTY-MATCH: the control exercises the same property AND would fail if the
defect were real (apply the counterfactual to the control). A control that cannot catch the break
neither lowers severity nor justifies dismissal.

Maturity, computed LAST per surface, top-down, first match wins. A finding counts against its `surface`,
or when `surface` is `shared`, against every surface in `affected_surfaces`:
- frontier = 0 critical and 0 high.
- strong = 0 critical and <= 1 high.
- solid = <= 1 critical and <= 3 high.
- nascent = otherwise.
The top tier remains reachable when you argued a property-matched compensating control; this prompt's
framing does not foreclose it.

## 16. COMMIT / PR MECHANICS

1. The base was derived ONCE in Section 5 step 1 and you are on
   `audit/background-pipeline-silent-loss-<sha>` (plus any `-rN`) created from it. This is a deliberate
   exception to the session-branch rule: `docs/contracts/git-ops.yaml` registers `audit/` as an extra push
   destination, and the audit needs a clean two-file diff off the audited base.
2. Pre-push gate: the YAML parses
   (`bin/venv-python -c "import yaml,sys; yaml.safe_load(open(sys.argv[1]))" audits/background-pipeline-silent-loss-<sha>.yaml`),
   the counting invariant holds, every K-id (or sub-id) is placed exactly once (Section 2), every id
   referenced from `summary`, `basis` and `top_gaps` exists in `findings[]`, and `wc -w` on the `.md` is
   at most 1500. IF any of these fails, fix it inside the two deliverables and re-check (at most 3
   times); if it still fails, record the failing check in `meta.contract_notes` and continue. Running
   `bin/venv-python -m scripts.validate --pre` is OPTIONAL and advisory; record an
   unrelated failure in `meta.contract_notes` and never fix it.
3. `git add` exactly the two deliverables, then
   `git commit -m "audit: background pipelines silent loss"` (append any attribution trailer lines your
   harness instructs). Use the session's configured identity and signing; do not override the author,
   disable or force signing, or amend. If a pre-commit hook rejects the commit, fix the cause inside your
   two deliverables and commit again; never bypass a hook.
4. `git push -u origin HEAD` as a tool call on its own (no pipe, redirect or second command). Retry
   network errors up to 4 times. IF the push is refused for a non-network reason (for example the
   harness allows only its assigned session branch): check `git log --oneline origin/main..HARNESS_BRANCH`;
   if it is empty, run `git switch -C <HARNESS_BRANCH>` (Section 5 step 1) at the same commit, publish
   that branch the same way instead, and record the substitution in the PR body. IF HARNESS_BRANCH holds
   commits of its own, or that also fails: end the turn with a final message naming the branch, the
   commit sha, the exact error and the `summary:` block.
5. Open the PR: `mcp__github__create_pull_request` (owner `otl-labs`, repo `ontheloop`, base `main`, head
   your branch, ready for review, not draft) when that tool exists; otherwise
   `gh api repos/otl-labs/ontheloop/pulls -X POST -f base=main -f head=<branch> -f title=<title> -f body=<body>`.
   Title: `audit: silent loss in background pipelines (S1-S7)`. Body: a 2-3 sentence lede, then the
   `summary:` block in a yaml fence, with any attribution lines your harness instructs placed where it
   says. IF both fail: end
   the turn with a final message naming the pushed branch, the sha, the error and the intended title and
   body. Then END THE TURN -- do not poll, do not merge, do not subscribe, do not self-approve. The human
   disposes of the PR.

## 17. GUARDRAILS

- Write boundary (closed list): the ONLY repository files you create or modify are
  `audits/background-pipeline-silent-loss-<sha>.yaml` and `audits/background-pipeline-silent-loss-<sha>.md`.
  You do NOT edit workflows, scripts, tests, contracts, Decisions, the roadmap, skills or commands; do
  NOT file or update a recommendation; do NOT dispatch or re-run a workflow, invoke a Lambda, apply
  Terraform, or read or set secret values. Make no AWS calls of your own: the only AWS traffic allowed
  is what Section 5's preflight makes itself and the rec reader commands of Sections 5 and 13. GitHub
  access is read-only GETs within the Section 11 budget, plus the branch push and the one PR creation
  call of Section 16.
- Never write an AWS account id, ARN, ExternalId, credential, secret value or internal hostname in either
  deliverable (public repository; Decision 290 clause 2).
- Precision over volume. Fewer than about 6 surviving findings is a valid result -- state it plainly; do
  not pad.
- A run that merely restates the candidates in Section 2 has failed. Every finding survives its dedup
  search (Section 13) and, where sampled, its counterfactual (Section 11).
- If an anchor does not resolve, record it in `meta.stale_anchors` and downgrade dependent items to
  HYPOTHESIS -- never invent, never abort.
