# Silent loss in background pipelines: audit of c2700fdf

Companion to `background-pipeline-silent-loss-c2700fdf.yaml`, which is the system of record.

## Outcome

Thirteen findings survive over the eleven surfaces audited (S1-S7 plus four admitted): three high, nine medium, one
low; six are novel and seven extend an owning item. Three were observed losing work in the measured week
with every signal green: a merged rec left open by a green CI run, 23 cancelled watched runs with no rec,
and a skipped fleet liveness sweep.

## Findings, ranked

| ID | Sev | Surface | Finding |
|---|---|---|---|
| SL-01 | high | S1 | The trailer census misread its own run's full-tier state; rec-5274 was deferred by a green run and no later run picks it up (observed, open 26 hours later). |
| SL-02 | high | S2 | Watched runs that end cancelled or timed out reach neither CI RCA nor its watchdog (23 of 30 non-success watched runs in 7 days). |
| SL-03 | high | S3, S7 | A red convergence-health leg skips the liveness and dispatch-integrity sweep, and nothing reads that red (observed for one tick). |
| SL-04 | medium | S1, S2, S7, S8 | Dependabot merges armed with the default token reach main with no push run; nothing reconciles main commits with CI runs (2 of 2 sampled). |
| SL-05 | medium | S2 | Main Canary keeps the 60-minute limit ci.yml dropped; 19 of 71 runs timed out. |
| SL-06 | medium | S7 | Budget-breach ingest reads one page of 100 with no cursor; its warning is always on (1,032 retained; page spans 12.7 hours). |
| SL-07 | medium | S1 | Nothing reconciles trailer-named recs with closures; refusals leave only log lines (103 named, 99 closed). |
| SL-08 | medium | S6 | Deploy gate and code-drift sensor share a path list that omits two files bundled into the DuckLake Lambda zips. |
| SL-09 | medium | S3 | The dispatcher integrity read looks back a fixed 3 hours; a longer gap leaves runs unexamined. |
| SL-10 | medium | S8 | The content-reader and persona-image channels have no withheld-deploy signal. |
| SL-11 | medium | S10 | Ops-catalog `control_health` and `merge_ops` have no absence alarm. |
| SL-12 | medium | S9 | terraform-drift lock skips are green and uncounted. |
| SL-13 | low | S3 | The dispatcher's skip window matches any run; rows rec-5971 adds would have ticks masked by no-op event runs. |

## Answers

- **Q1 (loss paths): silent.** Eight surfaces have a path that drops a unit with everything green. S4 and
  S5 have only self-healing or typed paths; S11's one silent path is owned by rec-4734.
- **Q2 (external figures): assumed-broken.** S1 assumes the Actions API shows a run's final state seconds
  after its job ends, and S2 keeps a stale 60-minute canary limit. Several lookbacks sit at 1.1x to 1.5x of
  the worst measured gap.
- **Q3 (conservation): absent.** Only S9 reconciles against an independent count and reds on a gap. S1 has
  an independent denominator (trailers on main) and does not read it.
- **Q4 (fail-open guards): undocumented-fail-open.** The seven pinned guards fail closed or are documented;
  the trailer-range check fails closed quietly. Two guards in admitted surfaces are undocumented. No machine
  check notices a skipped prose run or push hold.
- **Q5 (watched): unwatched.** Most surfaces are watched for one failure shape only: CI RCA sees a failure
  conclusion, the liveness sweep sees 24 hours without a success, and the sweep itself is unwatched. S11's
  vacuous green counts as liveness.
- **Q6 (scheduler move): most-survive.** Eleven findings survive, two worsen, none is fixed.
- **Q7 (Decision 250 reach): insufficient.** The one enforced expectation counts Claude-Session trailers
  and excludes persona roots by its own text; the two residuals are unbuilt and keyed per captured root or
  per run. A light per-stream declaration should extend to non-table pipelines.
- **Q8.** Alarms can be silent sinks (2,600 open recs; sensor recs get no dedicated surfacing; one shared
  e-mail subscription). The inactivity sweep can close a problem that only stopped being re-detected. No
  register lists every pipeline with volume and cadence; the taxonomy map could. A doubling of
  persona-verdict volume first breaks the budget-ingest page silently. Own questions: not every main commit
  gets a push run; one warning is permanently on; a green scheduled run does not prove work was done.

## The scheduler move (rec-5113, rec-5971)

- **Fixed by it (recorded as migration inputs, not findings):** the watchdog's 30-hour window against a
  20 to 25 hour worst gap; the security probe's 25-hour window against 21.7 hours; the verification
  monitor's one-day unit; the causal-chain probe's 24-hour aged band.
- **Worsened by it:** SL-03, because rec-5974 makes the skipped-step sweep and the dead-man alarms
  load-bearing for every loop; SL-13, because registered workflows with push or `workflow_run` triggers
  would have dispatches masked.
- **Unchanged:** the other eleven. A reliable clock does not add an absence alarm on each consumer's own
  output; S10 is already on an AWS clock and shows that gap.

## Could not verify

**Meta flags set to true:** none (`degraded_dedup` and `api_unavailable` are false).

**Stale anchors:** `docs/DECISIONS.md:3596`; the Decision 250 header is at line 3598.

**HYPOTHESIS findings:** none as a whole. Sub-claims that are not confirmed:

- SL-01: the cause of the false read is inferred (a lagging or incomplete Actions API answer).
- SL-04: the stranded-sweep call site was not observed.
- SL-08: the 2026-11-14 run log was not read.
- SL-09: reachability rests on the composer's 9.8-hour gap.
- SL-13: the one-day-in-four masking rate is an estimate.

**Contract notes:**

- scope: codeql excluded (per-event validator; its cron re-scans the same tree).
- scope: ghas-probe excluded (synthetic probe that makes its own unit).
- scope: dedup-probe excluded (synthetic probe that makes and cleans its own unit).
- scope: platform_security_heartbeat_canary excluded (a lost tick is what its alarm catches).
- scope: the S3 bucket notification to the findings processor excluded (no live producer).
- scope: the hourly scheduled-agents rule excluded (declared disabled).
- scope: decision-census, dependabot-stranded, derived-list-scan and feedback-loop qualify but exceed
  the cap of 4.
- empirical: 27 of 40 API calls and 4 of 5 log downloads used; one call (an Actions variable read) was
  refused by the session proxy and answered from a job log.
- empirical: Section 11 gaps were not re-measured; the 9.8 and 9.7 hour dispatcher-backed gaps sit oddly
  beside main-canary's 3.0 hours.
- empirical: the trailer count was re-measured later than the composer's (103 and 99, not 99 and 96).
- method: surface traces ran as parallel read-only sub-sessions; the composing session made every API
  call and re-read the cited lines of every finding.
- q1: S11 is `partially-silent` and `frontier` by the rules as written, although its silent path is owned
  (rec-4734) and unbuilt.
- meta: the model identifier is withheld by session policy.
- dedup: searches for SL-10, SL-11 and SL-12 ran one or two pages, not three.
- validate: `scripts.validate --pre` was not run (optional).
- aws: nothing was read live in AWS; SL-11 rests on Terraform, handler code and AWS defaults from general
  knowledge.
