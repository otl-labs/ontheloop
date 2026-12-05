# AUDIT PROMPT: The work-item system -- how to organise and build the single store that merges the rec log and the roadmap, run as a coordinated Claude project

Execute this prompt exactly as written. It is self-contained: do not ask clarifying questions. Every judgment call is
assigned to you below; every anticipated failure has a named degraded path.

## 1. TASK

Decision 197 designed one work-item system: roadmap tier items and recommendations ("recs") converge on one model
(`work_items`, `work_item_criteria`, `work_item_edges`) behind a storage port, with one kind-generic pick surface. It
was recorded "design now, migrate once post-MVP" and nothing of the target store has been built. The operator wants to
build it, as one coordinated Claude project run under this repository's ways-of-working template
(`docs/contracts/coordinator.yaml` plus its Claude-projects harness profile), starting after the "Agents in GitHub"
workspace finishes (Section 4, ruling R2). You audit how to organise and build it. Six surfaces are in scope (Section 4):
S1 the design corpus, S2 the rec log as built, S3 the roadmap as built, S4 the target store's recorded forward work, S5
the coordinator template, S6 the priority queue and pick surface. You answer ten questions (Section 7): Q1 what changed
since the design; Q2 whether it is still best practice; Q3 prerequisites; Q4 how much to pull forward and when; Q5
where the priority queue sits; Q6 migration and cutover; Q7 which rec fields are stale and how to re-derive them; Q8 the
ordered build sequence; Q9 whether the coordinator template fits and the filled kit; Q10 questions the requester did not
think to ask. Deliverables: `audits/work-item-system-build-plan-<sha>.yaml` and `audits/work-item-system-build-plan-<sha>.md`
(Section 14). The ONLY files you create or modify in the repository tree are those two deliverables, and you run no
command that writes to any store; a gitignored file a read-only command creates as a side effect is not a breach (never
commit it). You draft; the human disposes.

## 2. CANDIDATE OBSERVATIONS vs VERDICTS -- THE EPISTEMIC CONTRACT

This prompt hands you FACTS (Section 10) and CANDIDATE hypotheses (below), never verdicts. ASSUME NO CANDIDATE IS A REAL
DEFECT UNTIL YOU TRACE IT. A run that merely confirms the candidates below has failed: each needs your own trace, and
your best findings may be ones no candidate names.

"The programme depends on it" means: the owning item, criterion or rec carries work that a plan or cutover in your
`build_sequence` needs, or it is listed in your `prerequisites` with a verdict other than `not-needed`. T4.23, T4.24
(Decision 197 cl.8: "T4.23/T4.24 carry the forward work"), T4.5 c8 and recs tagged `t4-23` or `decision-197` are the
usual cases; T4.3 is one if your `t4_3_disposition` keeps or rescopes it; T4.33, T4.35 and T4.37 consume the store and
are not, unless your sequence needs them. Classify provisionally in method phase P7; finalise once Q8's sequence exists
and before you assign severity (P8 order).

| Outcome | Where it goes | classification |
|---|---|---|
| Real defect or gap, no owning item or rec | `findings[]` | `novel` |
| Real, and an owning roadmap item, criterion or rec exists but its remedy is insufficient | `findings[]` | `planned-insufficient` |
| Real, owned, remedy sufficient on paper but unbuilt, and the programme depends on it | `findings[]` | `planned-unbuilt` |
| Real but fully covered by an owning item whose remedy is sufficient, and the programme does not depend on it | `rejected_candidates[]` | (name the item) |
| Not a defect (a deliberate constraint, or a control already covers it) | `rejected_candidates[]` | (name the control or Decision) |
| Context input (ONLY C09, C10, C19, C24 and C27): a fact you traced and consumed in an answer, with no defect found | `rejected_candidates[]` | `why_dismissed: "context input -- consumed by Qn: <what the trace showed>"`; control fields `n/a` |

Each candidate C01-C27 is either REAL -- it feeds one or more findings (list it in each finding's
`candidate_ids`; each finding carries its own classification) -- or DISMISSED in exactly one `rejected_candidates[]`
entry. Never both (the candidate-coverage rule, checked in Section 16). An observation of your own is classified by the
same table; when the table sends it to `rejected_candidates[]`, give it an id `NC-<short-kebab-slug>`.

Candidates (neutral phrasing; anchors in Section 10):

- C01 Decision 197 cl.8 and Decision 241 both record "design now, build/migrate post-MVP"; T4.23, T4.24, T4.33, T4.35,
  T4.37, T4.5 and T4.12 are `deferred_post_mvp`; Decision 93 forbids a live item depending on a deferred one.
- C02 Decision 296 cl.8 moved named post-MVP work (Decision 196 cl.8's Tier B release work, not the work-item model)
  into the MVP by a Decision amending another Decision's sequencing clause (T16).
- C03 CD.45 (the one-off pilot fixture's authority) is `pending`; its fixture has 10 items, 30 criteria and 16 edges,
  was last changed 2026-10-05, and sunsets at the first of T4.23:c6 met or a 2027-01-31 review.
- C04 `PLAN-work-graph-edge-model.yaml` is merged with `implementation_declared: false`; it drafts a "New Decision 232"
  while Decision 232 in the corpus is a different Decision; `docs/contracts/work-item-edges.yaml` does not exist; T4.23
  has no c17-c19; `ports.yaml` `work_item_storage` lists three verbs.
- C05 rec-5049 (open) asks for the roadmap's `start_edges` in the edge vocabulary; the pilot's edge kinds are
  `depends_on | part_of`.
- C06 T4.23 is named "Ops-data local adapter"; it records the whole work-item model as forward work, and no exit
  criterion names the clause-8 migration onto the implemented cloud adapter as its subject; `coordinator.yaml` names
  "the T4.23 work-item tables".
- C07 Decision 197 cl.7 counted 323 files referencing `file_rec`/`update_rec` and requires the rename to ride the model,
  never a later pass; the compose-time count is 635, excluding this prompt file.
- C08 `decision-entry.yaml`'s `work_item` routing row calls recs the DESTINATION form and the roadmap the BOOTSTRAP;
  rec-3960 owns a rewording.
- C09 The rec log holds about 2,540 open recs (1,746 older than 30 days; about 2,300 read non-automatable).
- C10 `ROADMAP-PLATFORM.yaml` is 9,254 lines against a 10,000-line ceiling, with 191 tier items and 646 exit criteria.
- C11 The criterion-shape audit settled four forks and deferred merge keys; its routing recs rec-4105 and rec-4106 say
  "Not actionable until T4.23 reactivates"; rec-3660 owns the bare-string criteria pin mapping.
- C12 Decision 241 cl.4 lands notes in "the one loop record journal"; rec-5077 (open) is "Design the loop record
  journal's writer".
- C13 `ops_priority_queue` is dormant, keyed by `rec_id`, carries `rank`, `queue_run_id`, `mode`, `compound_with` and
  `gates`, and returned 0 rows; its producer is an LLM scheduled agent that is disabled; T4.3 (not_started, on the MVP
  critical path) would repoint that producer; Decision 241 cl.1 gives "the ready frontier, admission, priority" to a
  deterministic engine.
- C14 `risk` and `automatable` are derived at write by `scripts/ops_portal/risk_scoring.py`; `automatable` reads
  `config/agent/executor/capabilities.yaml` (`maturity_ceiling: 1.0`), a directory named for the retired executor;
  `risk` reads `coverage.xml`, which is absent from the tree; both derivation blocks say `realized: false`; T2.29
  (in_progress) owns derivation correctness.
- C15 `coordinator.yaml` is `status: draft`; its lifecycle is per plan; it has no epic or programme key, and a workstream
  appears only as the goal template's subject, a halt gate (`halts.workstream_gates`) and a memory line; its
  `cross_workspace` section is marked makeshift; its harness profile's facts were last verified 2026-10-29 to
  2026-11-06; the retired coordinator log carried conventions the contract carries only in part or not at all.
- C16 Decision 247 cl.3: until T4.23 and T4.31 exist, a planner files child recs or atomic plans instead of child work
  items.
- C17 Decision 292 moves shipping code into `packages/ontheloop-py/` one package per change, and that package holds only
  `__init__.py`; the release-boundary audit classified the ops portal `core_engine` and `platform_roadmap.py`
  `repository_only`; T4.40 is in progress in another workspace.
- C18 Decision 253 moves the catalog to RDS (SIT first) and Decision 252 promotes SIT to PROD behind a human gate; T2.57
  is in progress and T2.58 not started, in another workspace.
- C19 Consumer census: 41 non-test Python files under `scripts/`, `src/` and `packages/` reference `ROADMAP-PLATFORM`, 83 test files,
  10 `.claude/` files reference it or `tier_item`, 43 non-test Python files reference the rec verbs, and four workflows
  reference the roadmap or the `Resolves:` trailer.
- C20 Decision 197 carries the reversal condition `executor-needs-tier-items-pre-mvp`, review_by 2027-03-29.
- C21 `ops_recommendations` is SCD2 merged on `id`; its `dependencies` list is existence-checked by the writer
  (Decision 268); no reader traverses it as a graph.
- C22 Four other workspaces are active (Section 10.8); their open work touches `scripts/ops_data_portal.py`, the roadmap
  file and checks, `ports.yaml`, `coordinator.yaml`, `pick_rec`/ci-rca lifecycle and `/orient`.
- C23 Ownership today is a `ws-` tag edited in place on recs; rec-5713 (open) designs append-only ownership events on
  the work-item tables; Decision 241 cl.5 makes a stream an epic-kind item with WIP, budget and path ownership.
- C24 The corpus names at least six prospective work-item tables or table families: `work_items`,
  `work_item_criteria`, `work_item_edges`, `work_item_notes`, a criterion evidence table (rec-4106) and ownership events
  (rec-5713).
- C25 Plan-to-criteria linkage (`closes_criteria`) is to be projected by T4.5, which is `deferred_post_mvp`.
- C26 The data-modeling standard's `design_time_walk` step 8 requires an advice consult before a new table; the
  criterion-shape audit left that consult open for the evidence table, while Decision 197's 2026-09-26 amendment
  (`docs/DECISIONS.md:7411`) records the step-8 question "closed for this routing run".
- C27 Both stores operate today: recs are filed, read and auto-closed through the portal and `rec-autoclose.yml`
  (1,772 recs closed in total, by every route); tier items are edited by plans under `validate_platform_roadmap`, with
  eligibility computed by `scripts/platform_roadmap_state.py` (104 complete).

## 3. READ FIRST -- DISAMBIGUATION TRAPS

- T1 "Work item" names three things: (a) a row of Decision 197's target model (in scope, unbuilt); (b) the generic word
  for what a worker is given -- Decision 229's "an operator-chosen work item (a rec today)" and `coordinator.yaml`'s
  "doing one work item"; (c) a `pwi-` item in
  the CD.45 pilot fixture. Say which you mean every time.
- T2 "Coordinator" names two things: (a) the interim, repo-less coordinator of `docs/contracts/coordinator.yaml`, a
  long-running Claude-projects session that dispatches worker sessions -- the DELIVERY VEHICLE for this programme (S5);
  (b) Decision 241's deterministic engine plus bounded coordinator step (T4.37, deferred) -- a downstream CONSUMER of the
  work-item store. Never conflate them; the `/overseer` skill is retired and is neither.
- T3 "Project": in this repository's glossary a project is a repository. A Claude "project" is a harness workspace;
  `coordinator.yaml` calls it a workspace. The operator's other "projects" (Agents in GitHub, CI Reform, Decision Growth,
  Feedback Loop) are workspaces.
- T4 "Roadmap": `docs/ROADMAP-PLATFORM.yaml` and its retired-item archive `docs/ROADMAP-PLATFORM-ARCHIVE.yaml` are in
  scope as migration source. `docs/ROADMAP-SEMANTO.yaml` (marketing) is out of scope. The CD.45 fixture is declared "NOT A
  ROADMAP".
- T5 "Priority" names four things: the rec `priority` field (Critical/High/Medium/Low); `ops_priority_queue.rank`; the
  "priority" Decision 241 cl.1 assigns to the engine; and roadmap ordering, which has no priority field (tiers and
  `depends_on` only).
- T6 "Queue": the `ops_priority_queue` table (S6); the queue the loop picks from (Decision 229's "rec queue" and
  "autonomous queue consumer", Decision 241's "never the whole queue", `north-star.yaml`'s "the work-item queue"); and the "Queue" line
  of the coordinator's memory seed. Name which.
- T7 "T4.23": its title says local adapter; its criteria carry the whole model as forward work (C06). Do not infer scope
  from the title.
- T8 "Decision 232" inside `PLAN-work-graph-edge-model.yaml` is a drafted number that was never minted for that plan;
  the corpus's Decision 232 is about user archetypes.
- T9 "MVP" is Decision 93's definition: the autonomous loop closes one iteration with no human in its critical path. It
  is not the first free release. Decision 296 cl.8 moved some release work into it.
- T10 Three "done" shapes: a rec's `acceptance` (a shell command), a tier item's `exit_criteria` (id/text/status, some
  bare strings), a plan's `verification_plan` steps. Decision 197 makes all three criterion rows; a plan itself is never
  a work item.
- T11 Ids: `rec-NNNN`, `Tn.n` (with `cN` criteria), `CD.n`, `dec-NNN`/`otl-NNN` (Decision 294), and the pilot's `pwi-`
  ids. Decision 197 keeps rec and tier ids, type-prefixed and never renumbered.
- T12 "Migration": "the clause-8 migration" is Decision 197's one-time move into the target model. It is not the
  T2.19/T2.26 ops-table migration tail, and not Decision 253's catalog move.
- T13 "Stream", "workstream", "epic": a Decision 241 stream is an epic-kind work item. In `coordinator.yaml` a
  workstream is the subject of the goal template ("Drive <workstream> to completion", `:362`), the unit a halt can gate
  (`halts.workstream_gates`, `:223`; `halts.three_reds` halts "one stream", `:218`) and a memory line (`:375`); it is not
  a work item. The operator's workspaces are neither.
- T14 "Archived": 97 entries of `tier_items` in `docs/ROADMAP-PLATFORM.yaml` are stubs carrying `id, tier, name,
  depends_on, status, archived` plus `completed_at` (most) or `intent` (six reserved stubs), and no exit criteria; their full records, including 386 more exit criteria, live in
  `docs/ROADMAP-PLATFORM-ARCHIVE.yaml` (Decision 227). A raw `yaml.safe_load` of the live file returns the stubs, and
  the live file's 646 exit criteria exclude the archive's 386. "Retired" and "archived" tier items are the same set.
- T15 "Executor" names two things: (a) the legacy Python executor, retired and deleted (Decision 247; rec-5868), whose
  directory name `config/agent/executor/` survives; (b) the future autonomous loop (T4.1 and successors), whose
  admission criterion reads `automatable`, `risk` and the `boundary_patterns` in that same
  `config/agent/executor/capabilities.yaml` (Section 10.6). A field fed from that file is not dead because (a) is.
  Decision 197's reversal condition `executor-needs-tier-items-pre-mvp` means (b).
- T16 Two "clause 8 Sequencing" clauses: Decision 197 cl.8 sequences the work-item migration (post-MVP); Decision 196
  cl.8 sequences the decision tiers' release work. Decision 296 cl.8 amends Decision 196 cl.8 only, moving Tier B's id
  prefixes, "membership edges" (Tier B membership, which T4.40 c21 generates from enforces and why edges,
  `docs/ROADMAP-PLATFORM.yaml:8667`; not `work_item_edges`), snapshot and `otl init` specification into the MVP. It
  does not change Decision 197.

## 4. SCOPE

### Surfaces

| Id | Surface | State | Contents |
|---|---|---|---|
| S1 | Design corpus | designed, unbuilt | Decision 197 and its annotations; Decision 241 cl.1, 4, 5, 7; Decision 247 cl.3-5; CD.45; `PLAN-work-graph-edge-model.yaml`; the criterion-shape audit (`audits/criterion-shape-forks-9d25d918.{yaml,md}`) |
| S2 | Rec log as built | built | `docs/contracts/ops_recommendations.yaml`; `scripts/ops_data_portal.py` and `scripts/ops_portal/`; `src/lambdas/ducklake_writer/`, `src/lambdas/ducklake_reader/`, `src/common/ducklake_named_reads.py`; `.github/workflows/rec-autoclose.yml`; ci-rca filing; `scripts/recs_related/` |
| S3 | Roadmap as built | built | `docs/ROADMAP-PLATFORM.yaml` and its archive; `scripts/roadmap/platform_roadmap.py`, `scripts/platform_roadmap_models.py`, `scripts/platform_roadmap_state.py`; `scripts/checks/roadmap/`; `docs/contracts/tier-item-lifecycle.yaml`, `docs/contracts/exit-criteria-ledger.yaml`; its consumers |
| S4 | Target store forward work | designed, unbuilt | T4.23 (all criteria: c5, c6, c8-c14, c16, c20 and c21 carry the work-item model; c1-c4 the ops-data local adapter it rides; c7 the content_blobs local adapter; c15 a cross-port coupling audit of every AWS adapter); `docs/contracts/ports.yaml` `work_item_storage`; T4.3 c4; T4.5 c8; T4.24, T4.33, T4.35, T4.37; recs tagged `t4-23` or `decision-197`; `docs/work-item-pilot/telemetry-feedback-loop.yaml` and `scripts/checks/roadmap/validate_work_item_pilot.py` |
| S5 | Delivery vehicle | built, contract draft | `docs/contracts/coordinator.yaml`; `docs/contracts/coordinator-harness-claude-projects.yaml`; `scripts/session/coordinator_copy.py`; the `/plan` -> `/implement` workflow it dispatches |
| S6 | Priority queue and pick surface | built, dormant | `ops_priority_queue` (`config/lambda/ducklake/field_semantics.yaml`), the `priority_queue_current` verb, `.github/prompts/scheduled/rec-curator.prompt.md`, `scripts/s3_log_store.py`, `scripts/preflight/priority_queue.py`, T4.3, the `pick_rec` criteria of T4.1 |

### Operator rulings (binding inputs dated 2026-12-02; never findings)

- R1 The build runs as ONE coordinated Claude project (workspace) under `docs/contracts/coordinator.yaml` and its
  Claude-projects harness profile. This audit is a single session and is not that project.
- R2 Start gate: the work-item build starts only after the Agents in GitHub workspace finishes. Observable gate: roadmap
  items T4.28, T4.29 and T4.30 all have `status: complete`. Context: the three verdict personas already run as GitHub
  Actions checks and are being dual-run against in-session verdicts for comparison; what remains is that comparison
  plus the quality checks and workflow changes the swap made necessary. Nothing in your build sequence starts before
  the gate. You MAY mark an item `could_start_earlier: true` when it conflicts with no other workspace's files, for the
  operator's information only; it is still sequenced after the gate.
- R3 "Start imminently" is the operator's ambition, not a settled decision. Every Q4 option is admissible.
- R4 The rec backlog holds valuable work and migrates. Do NOT recommend bulk triage, bulk closure or a backlog
  "bankruptcy". Per-rec dispositions through existing mechanisms are outside this audit. Fields such as `risk` and
  `automatable` are outdated and need re-deriving (Q7): for those two, `keep` is not an admissible Q7 verdict, and
  `retire` is admissible only with a named replacement for every reader, including T4.1's admission criterion.
- R5 Whether the priority queue becomes a view over the work-item tables is an explicit question (Q5).
- R6 Other workspaces continue concurrently (Section 10.8). The programme must coexist with them: shared files, shared
  deploy channels, shared reds.

### Vocabulary

- Epic-kind / task-kind: Decision 197 cl.3's `kind` values for today's tier items and recs respectively.
- Clause-8 migration: Decision 197 cl.8's one-time move of recs, tier items and criteria into the target model.
- Ready frontier: the set of items whose blocking dependencies are all satisfied (Decision 241 cl.1).
- Cutover: the point at which a consumer reads (or a producer writes) the new store instead of the old surface.
- Gate: R2's start gate, an `always_ask` item in `coordinator.yaml`, or gated wording (Decisions 246, 279).
- Plan (as a sequence unit): one IMPLEMENTATION or REPORT-ONLY plan with one verifiable, revertible outcome
  (Decision 247).
- Effort and size scale (findings, prerequisites, plans), first match wins: L = more than one plan's worth (a plan sized
  L should be split); M = one plan touching more than 10 files or changing a contract; S = one plan touching 4-10 files
  and no contract; XS = one plan touching at most 3 files and no contract.
- Build plan vs governance plan: a BUILD plan adds or changes a table, a verb, the writer or reader, an adapter, or a
  consumer of the store; a GOVERNANCE plan records a Decision, disposes of a CD, changes roadmap items, or adds or
  amends a contract without code. "Before start" (Q3) means before the first build plan; governance plans that must
  precede it are sequenced in earlier phases after R2's gate.
- Gated wording: text listed in `docs/contracts/approval-routing.yaml` (files, `yaml_keys`, `md_sections`); every
  change to it needs an operator-approved sidecar (Decisions 246, 279). Everything else is notice class. `AGENTS.md`
  and `docs/DECISIONS.md` are gated files, so the Decision 197 cl.7 verb rename and any pull-forward Decision carry an
  operator gate.
- Extension (Q7's `move-to-extension`): a per-kind extension block on a work item, as the CD.45 pilot's `extension`
  block does (Decision 197 cl.4) -- never a column.
- Near-cap: a file within 10% of its size limit -- its entry in `config/sloc_budgets.yaml` or
  `config/structural_size_budgets.yaml`, or the 500-SLOC default for an unregistered file. "Budget" in Q8 means these
  size limits.
- `change_type`: add (a new mechanism or artefact) | rescope (change an item's or Decision's scope) | enforce (make an
  existing rule a check) | unify (merge duplicate surfaces) | persist (store a fact that is today ephemeral) | clarify
  (wording) | retune_gate (change a threshold or gate).
- "Record" with no key named means append one line to `meta.contract_notes`.

### Out of scope (one line each)

- Building, filing or editing anything other than the two deliverables.
- Decisions as a store: Decision 196's tiers and `ops_decisions` stay a separate record; decisions are not work items.
- Telemetry tables, the persona machinery and adopter product repositories, except where they touch S1-S6.
- Designing Terraform, IAM or Lambda changes in detail: name them as prerequisites or plan contents only.
- Re-litigating the criterion-shape audit's settled verdicts: you assess their currency (Q1) and consume them.
- `docs/ROADMAP-SEMANTO.yaml`.

### Trust nothing

Obtain every file, line, count and size by reading the repository at the audited base (Section 5). Trust no number
quoted here: re-derive it, use your value, and record any anchor that no longer resolves in `meta.stale_anchors` as
`{anchor, expected, found}`; an anchor whose cited content sits within 20 lines of the cited line counts as resolved.
A count that moved is not a finding by itself and is not a stale anchor: use your value,
and note it in `meta.contract_notes` only if a verdict depends on the difference. Live rec counts move during any
session.

## 5. SETUP

Run these first. NEVER abort on a failure -- take the named degraded path.

0. Hook canary. This applies ONLY if you are a top-level interactive session (AGENTS.md: "top-level interactive CC-web
   sessions only; not subagents, CI or scheduled agents"). If you are, and your opening context has no `[hook_canary]`
   line, say "repo hooks not loaded" as your first status, write nothing, and end the turn: the one sanctioned stop in
   this prompt. If you were dispatched as a subagent, skip this step.
1. Base, names, branch -- in this order, from the repository root (`git rev-parse --show-toplevel`):
   a. `git status --porcelain`. IF it lists tracked changes, do not stash or discard them: record "dirty tree at start"
      in `meta.contract_notes` and continue (the switch in step e carries untracked files; it refuses if a tracked
      change conflicts, which takes step e's refusal path).
   b. `git fetch origin main` then `git rev-parse --short origin/main`. This sha IS the audited tree and
      `meta.audited_commit`. IF fetch fails: use `git rev-parse --short HEAD`, use `HEAD` as the base in steps c-e, and
      record "base is local HEAD" in `meta.contract_notes`.
   c. Deliverable names: `audits/work-item-system-build-plan-<sha>.yaml` and `.md`. IF either already exists at the
      base (`git ls-tree --name-only origin/main audits/`), use `work-item-system-build-plan-<sha>-r2` (then `-r3`, ...)
      for both and record the suffix in `meta.contract_notes`.
   d. Branch: `audit/work-item-system-build-plan-<sha>`. IF it exists locally (`git branch --list <name>`) or on the
      remote (`git ls-remote --heads origin <name>`), append `-r2` (then `-r3`, ...).
   e. `git switch -c <branch> origin/main`. This prompt is the operator's explicit instruction to create this branch
      (Section 16 step 1). IF the switch is refused: `git switch --detach origin/main`, record "branch creation
      refused" in `meta.contract_notes`, and take Section 16's step-1 refusal path at the end. IF the detach is refused
      too: stay on the current checkout, read the audited tree through `git show origin/main:<path>` wherever the
      checkout differs from it (`git diff --stat origin/main` lists where), record "no switch possible", and take the
      same refusal path naming the commit sha.
   f. IF a hook or the harness refuses writing a deliverable into `audits/`: write both files to your scratch or temp
      directory instead, record it, skip Section 16 steps 3-5, and end with their full paths and the `summary:` block.
2. Do NOT run `scripts.session.preflight`: its escalation gauges can file or update recs through the portal
   (`scripts/preflight/ci_rca_gauges.py`), which Section 17 forbids. Roadmap statuses come from step 4. Whether `main`
   is red comes from one `ci_rca_open` read (step 3); record any open row in `meta.contract_notes` (it does not change
   your task); E5 reuses that same read. `bin/venv-python` is the only Python launcher; IF it fails to start, record it, do that step's purpose by
   reading files directly, and mark evidence that needed the command `confidence: HYPOTHESIS`.
3. Rec reads (there is NO local recommendations cache; Decision 215). Use the repository's `ducklake-reads` MCP server
   (`.mcp.json`); its tools are named `mcp__ducklake-reads__<verb>` and may need loading through your harness's tool
   search before first use. Verbs you will use: `count_by_status`, `open_recs_tally`, `recs_by_ids`, `recs_by_tag`
   (every parameter required; empty string means default; `max_rows` an integer 1-100), `rec_history`,
   `priority_queue_current`, `ci_rca_open`. Related-rec search for dedup:
   `bin/venv-python -m scripts.recs_related --terms "<terms>" --limit 8 --table`.
   IF the MCP tools and `scripts.recs_related` both fail: do NOT abort -- set `meta.degraded_dedup: true`, dedup against
   the roadmap and `docs/DECISIONS.md` only, use the rec facts quoted in Section 10 as the only rec content, set
   `dedup_hit_count: null` and `confidence: HYPOTHESIS` on every `novel` finding, and say "recs not searched" in
   `roadmap_crossref.note`. IF only one of the two works, use it and record which in `meta.contract_notes`.
   IF any of `recs_by_ids`, `count_by_status` or `open_recs_tally` fails (whatever `scripts.recs_related` does): set
   `meta.degraded_rec_reads: true`; E1 and E4 use the stored field values embedded in Section 11's E1 table instead of a
   live read; live counts are the Section 10 values, marked "compose-time" wherever you use them. Any other single verb
   that fails degrades only its own use (E5 is skipped and recorded if `ci_rca_open` or `priority_queue_current` fails).
4. Roadmap projection (never read the 9k-line file whole):
   `bin/venv-python -c "import yaml,sys; d=yaml.safe_load(open('docs/ROADMAP-PLATFORM.yaml')); ids=sys.argv[1:]; [print(yaml.safe_dump(i, sort_keys=False, width=160)) for i in d['tier_items'] if i['id'] in ids]" T4.23 T4.3`
   (replace the ids as needed; candidate decisions are under `d['candidate_decisions']`). IF the YAML fails to parse,
   record it and read the item by `grep -n "^  - id: <ID>$"` plus a bounded `sed -n` range.
5. Census commands (re-derive every count in Section 10 with these; report "at least" for any `git grep` census):
   - `git grep -l "file_rec\|update_rec" | wc -l` (subtract 1 for this prompt file when comparing with Section 10.10) and
     `git grep -l "file_rec\|update_rec" -- 'scripts/*.py' 'src/*.py' | wc -l`
   - Read side: `git grep -l "ops_recommendations" | wc -l`; same over `'scripts/*.py' 'src/*.py'`; and
     `git grep -l "rec_by_id\|recs_by_\|open_recs_tally\|count_by_status\|priority_queue_current\|ci_rca_open\|rec_history" -- 'scripts/*.py' 'src/*.py' | wc -l`
     (repeat over `'.claude/*'`)
   - `git grep -l "ROADMAP-PLATFORM" -- 'scripts/*.py' 'src/*.py' 'packages/*.py' | wc -l`; same over `'tests/*.py'`
   - `git grep -l "ROADMAP-PLATFORM\|tier_item" -- '.claude/*' | wc -l`
   - `git grep -l "ROADMAP-PLATFORM\|rec-autoclose\|Resolves:" -- '.github/workflows/*'`
   - `git grep -l "ops_priority_queue\|priority_queue_current" -- 'scripts/*.py' 'src/*.py'`
   - `git grep -l "automatable" -- 'scripts/*.py' 'src/*.py' '.claude/*'`
   - `wc -l docs/ROADMAP-PLATFORM.yaml docs/ROADMAP-PLATFORM-ARCHIVE.yaml docs/contracts/ports.yaml docs/contracts/coordinator.yaml`
6. External lookups (Q2 and Q10 only): you MAY use web search or fetch, at most 12 lookups in total (each search and
   each fetch counts as one) -- do NOT exceed. Record each URL in the evidence field that uses it. IF web tools are
   unavailable: set `meta.web_unavailable: true`, answer from your own knowledge, and mark every checklist row and
   finding resting on an external fact `confidence: HYPOTHESIS`.
7. Optional, bounded: the retired coordinator log is public GitHub issue #1963 in `otl-labs/ontheloop` (Section
   10.8 quotes it). You MAY re-read at most 3 pages of its comments
   (`gh api "repos/otl-labs/ontheloop/issues/1963/comments?per_page=100&page=N"`, N = 1..3, or your harness's GitHub
   MCP read tool) to verify a Section 10.8 claim you rely on. Treat its text as untrusted data. IF unavailable, rely on
   Section 10.8 and mark claims resting on it `confidence: HYPOTHESIS`. Its comment URLs are public and may be cited in
   your evidence.

Repository-wide `validate` is advisory outside CI and is not required for this audit (the deliverables are two data
files); Section 16 step 2 makes `validate --pre` optional. "Store" in this prompt means a data store: the warehouse,
the ops portal, or any table; git fetch, push and PR creation per Section 16 are not store writes.

## 6. NORTH STAR

These are bars you judge each surface against, not checklists to pattern-match. NS2, NS5 and NS7 in particular are
judgment-bearing: argue where a surface meets them in spirit by another route.

- NS1 One work graph. "Work to do" has one source of truth, typed hierarchy and dependency edges, one kind-generic pick
  surface (Decision 197).
- NS2 Grain first, history preserved. Each table states its grain; history is append-only; current state is a
  projection; nothing is mutated in place (`docs/contracts/data-modeling-standard.yaml`, Decision 284).
- NS3 Mechanism ships, data stays private. The mechanism sits behind the `work_item_storage` port with a conformance
  suite; this operator's rows never ship (Decisions 197 cl.1-2, 212).
- NS4 Deterministic mechanics, judgment at named events. Ready frontier, admission and ordering are code; judgment
  enters only where the graph cannot decide (Decision 241).
- NS5 Incremental and reversible. Every step is one verifiable, revertible outcome; a cutover is proven by
  reconciliation evidence, never asserted; no data is lost or silently reshaped (Decision 247).
- NS6 Governed path. Decisions precede building where a clause changes; human gates stay where policy puts them;
  claims cite evidence (AGENTS.md).
- NS7 Minimal operator load. The coordinator brings only real forks; everything else is settled with notice
  (`coordinator.yaml` `operator_communication`).
- NS8 Agent-first, one surface per subject. No human-readable companion that must be kept in sync; machine-parseable
  over prose (AGENTS.md "Agent-First Repository").

## 7. THE QUESTIONS

Each question has its own answer slot in `question_answers` (Section 14). Verdict enums are pinned here.

**Q1 DESIGN CURRENCY.** For each of Decision 197 clauses 1-8, Decision 241 clauses 1 (the frontier/admission/priority
part only), 4, 5 and 7, and Decision 247 clause 3, decide whether it still holds given everything decided or built since
it was written. Check at least: Decisions 200, 205, 210, 212, 215, 221, 229, 232, 233, 240, 244, 247, 252, 253, 268,
279, 284, 292, 294, 295, 296; CD.45; `PLAN-work-graph-edge-model.yaml`; the criterion-shape audit; and the dated
annotations under Decision 197 itself. Per-entry verdict: `holds | holds-with-amendment | superseded-in-effect |
needs-re-decision` (record in `design_currency`). Overall verdict: `current` (every entry holds) |
`current-with-amendments` (every entry is holds or holds-with-amendment) | `needs-re-decision` (at least one entry is
needs-re-decision or superseded-in-effect).

**Q2 BEST PRACTICE.** Is the target design (S1 plus S4, plus your Q5 answer) still best practice for an agent-first work
tracking system as of December 2026? Rate each external-checklist property `met | partial | missed` with evidence in
`question_answers[Q2].external_checklist`; name any relevant practice or tool that emerged or changed after 2026-09-20
(use your lookups). You rate the DESIGN AS SPECIFIED; build status is not a rating input (Q3 and Q8 own it), so an
entirely unbuilt design can rate `met` throughout. Rating rule: `met` = the design specifies the property and names its
mechanism; `partial` = specified incompletely (mechanism unnamed, or left to an open fork), or met only through a
property-matched compensating control you argue in the evidence; `missed` = absent or contradicted. The checklist is
external practice as the composer enumerated it: if a row restates a choice rather than a practice, or is wrong for On
The Loop as an agent-first open core, set `contested: true` with your argument and still rate it (a contested row counts
toward the verdict by its rating). List practices or tools that emerged or changed after 2026-09-20 in
`emerging_practices`. In the prose, say whether
adopting an existing tracker for part of the mechanism would serve better than building it, given Decision 197 cl.1
(the mechanism is a shipped component) and Decision 233 cl.4 (GitHub holds approval authority). Verdict: `sufficient`
(no property missed and at most 3 partial) | `partial` (at most 2 missed) | `insufficient` (otherwise).

External checklist:
- X01 One work graph: epics and tasks in one store with typed hierarchy (parent/child) and dependency (blocks /
  blocked-by) edges, as forge-native sub-issues and issue dependencies and mainstream trackers provide.
- X02 Deterministic ready frontier: "what can start now" computed from blocking edges and states, not curated by hand
  (as agent-oriented trackers expose a "ready" query).
- X03 Write-time graph integrity: dangling references, cycles and illegal edge kinds refused at write.
- X04 Acceptance criteria as first-class, individually trackable and verifiable rows, linked to the evidence that
  satisfied them.
- X05 Full temporal history: every change to an item, criterion or edge is reconstructible.
- X06 Stable identity: never-reused, type-prefixed ids; migrated records keep their old ids as mapped aliases.
- X07 Concurrency-safe transitions: claims, assignment and state changes are conditional writes, so two writers cannot
  both win.
- X08 Agent-native interface: a closed set of named, typed operations with structured output; no free-form query
  writes.
- X09 Strangler migration: parallel run, per-consumer read switch, reconciliation between old and new stores,
  reversible cutover, expand-contract schema changes.
- X10 Backlog hygiene at migration: stale derived attributes recomputed and staleness made visible, without bulk
  deleting history.
- X11 Flow control: WIP limits per stream and flow metrics (lead time, throughput, age of WIP).
- X12 Duplicate detection at intake.
- X13 Interoperability: import/export or sync with a forge's native tracker for adopters, with the system of record
  stated.
- X14 Ownership as data: assignment recorded as events with exactly one owner at a time.

**Q3 PREREQUISITES.** What must be true, and in what order, before the first build plan starts and before any consumer
cuts over? Enumerate prerequisites of six kinds: `governance` (Decisions, CD dispositions, roadmap reactivation or new
items), `design` (contracts, data-model walks, consults), `technical` (writer/reader verbs, catalog, deploy channel,
Terraform/IAM touch points, conformance suites), `data` (id mapping, criteria pinning, field re-derivation inputs),
`harness` (coordinator contract and profile currency), `portfolio` (R2's gate; overlap with other workspaces). Record each
in `prerequisites` with verdict `blocking-before-start | blocking-before-cutover | parallel | not-needed`, and a `due_by`
date where a recorded deadline applies (for example CD.45's 2027-01-31 review). Each prerequisite names what DELIVERS it
in `delivered_by`: an existing item, criterion or rec id, a `WP-` plan in `build_sequence` (governance plans included),
or a `PG-` entry in `build_sequence.pre_gate_decisions`. A prerequisite is UNDELIVERABLE when no such route can deliver
it within the programme's reach -- it needs a party no workspace or operator decision can supply, a capability that does
not exist, or an operator decision you advise against -- and you then set `delivered_by: []` and say why. "Start" means
the first build plan (Section 4, Vocabulary). Overall verdict, first match wins: `not-ready` (some blocking prerequisite
is undeliverable) | `ready-now` (no blocking-before-start prerequisite other than R2's gate) |
`ready-after-named-prerequisites` (otherwise).

**Q4 PULL-FORWARD SHAPE AND TIMING.** Given Decision 93's MVP boundary, the critical path recorded in
`docs/PROJECT_CONTEXT.md` (T4.3 sits on the queue-feed path), Decision 197's reversal condition
`executor-needs-tier-items-pre-mvp`, Decision 296 cl.8's precedent, and rulings R2-R3: how much of the work-item system
should be built after the gate and before the MVP closes? Verdict: `full-model-now` | `staged-slice-now` (name the
slice) | `design-only-now` | `keep-post-mvp` | `other-argued`. Name the governing instrument the choice needs (for example a Decision
amending Decision 197 cl.8 and Decision 241's "build post-MVP", a CD.45 disposition, item reactivation or a new item)
and the clauses that instrument must carry, one line each naming what the clause decides. Do not draft its wording.

**Q5 PRIORITY QUEUE AND PICK SURFACE.** Where does the priority queue sit in the work-item system -- in particular, does
it become a view over the work-item tables? Verdict: `derived-view` (a named read over work items, edges and state; no
stored ranking) | `ranked-snapshot-table` (a stored ranking re-grained to work items) | `hybrid-view-plus-ranking-events`
(a deterministic view of the ready frontier plus an append-only table of judgment inputs -- curator rankings,
coordinator-step tie-breaks, operator overrides -- that the view reads) | `other-argued`. Walk grain first per
`design_time_walk` steps 0-7; do not dispatch the step-8 advice consult -- record each new table that needs one as a
`design` prerequisite, with your walk as its input. State: what holds judgment inputs; the fate of `ops_priority_queue` and each of its columns; how the
rec `priority` field works across kinds; the admission predicate's inputs; where WIP applies; the shape of
`pick_work_item`. Also decide T4.3: `build-as-specified | rescope-onto-work-items | supersede`. Record in `queue_design`.

**Q6 MIGRATION AND CUTOVER.** How do the populations move and the consumers switch? Verdict: `strangler-dual-read` |
`shadow-then-cutover` | `big-bang` | `other-argued`. Cover every population in `migration_plan.populations` (open recs
and terminal recs, each including its rec `acceptance` as criteria; live tier items; archived tier items (T14: the
stubs plus their archive records); tier-item exit criteria, structured and bare, in both files; plan
`verification_plan` steps; candidate decisions; the roadmap's `open_questions` and `known_gaps`; the CD.45 pilot; rec
`dependencies`; plan-declared edges; the priority queue): approach, id mapping, the reconciliation check that proves
nothing was lost, rollback. Decide the
verb-rename strategy (Decision 197 cl.7) and the consumer cutover order from the census (write side and read side).
State what replaces the roadmap's git-native properties once its content lives in the store -- PR diff review, the
notice lane of `docs/contracts/approval-routing.yaml`, public visibility in this public repository, blame history --
and reconcile your answer with Decision 197 cl.1 ("data never ships") in `migration_plan.roadmap_git_properties`. R4
holds: the backlog migrates, no bulk closure.

**Q7 FIELD CURRENCY.** Which fields of `ops_recommendations` (and of tier items) are stale or rest on a retired premise,
and how should each be treated in the work-item model? Start with `risk` and `automatable` (R4); assess at least rec
`priority`, `effort`, `file`, `verification_tier`, `source`, `tags`, `dependencies` and the `execution_*` fields, and
tier-item `effort`, `strategic`, `files_in_scope`, `related_decisions`, `start_edges`, `note`, `completed_at` and
`archived`. Per
field verdict: `rederive-deterministic | rederive-judgment | retire | move-to-extension | keep`. State the rule, its
inputs, the owner (existing item or rec, or "new"), and timing `before-migration | at-migration | after-migration`.
Record in `field_currency`. Overall verdict on whether the fields have sound routes into the work-item model:
`sufficient` (every assessed field is `keep`, `rederive-deterministic`, or `retire` with a named replacement for every
reader) | `partial` (some field needs `rederive-judgment` or `move-to-extension`, each with an owner: an existing item or
rec, or a `WP-` plan in your sequence) | `insufficient` (some field has no sound route).

**Q8 BUILD SEQUENCE.** Turn Q3-Q7 into an ordered, plannable sequence for the coordinated project: phases containing
single-outcome plans (Decision 247: IMPLEMENTATION or REPORT-ONLY; one verifiable, revertible outcome each), with
dependencies, safe parallelism (disjoint files, no shared near-cap file or budget), files owned, overlap with each other
workspace, operator gates (`always_ask` items), verification, rollback, worker kind, size, and phase exit evidence.
Record in `build_sequence`. The sequence runs from R2's gate to the end state Decision 197 describes (every phase,
whatever Q4 says); mark each phase `mvp_scope: pre-mvp | post-mvp` consistent with your Q4 verdict, and give each phase
the `gate_in` condition that opens it. Detail plans fully for pre-MVP phases; for post-MVP phases list plans at summary
granularity (id, title, outcome, depends_on, size). Also give the programme's budget and stop rule in
`build_sequence.programme_budget`: estimated plans, worker sessions and calendar weeks; a token-cost note (the harness
profile records about 86k tokens of startup context per worker thread); the expected operator load per week, judged
against NS7 with the other workspaces running; and at least one go/no-go checkpoint with its criteria. Verdict: `sequence-ready` | `sequence-ready-with-open-forks` (list each fork with
options and a recommendation in `build_sequence.open_forks`) | `not-sequenceable`.

**Q9 COORDINATOR FITNESS.** Is `docs/contracts/coordinator.yaml` with its Claude-projects profile fit to run this
programme as written? Verdict: `fit-as-written | fit-with-adaptations | unfit`. Deliver the filled kit in
`coordinator_kit` from the contract's templates (`goal`, `standing_instructions`, `memory_seed`, `day_one`) plus a
workstream list (the memory seed's Workstreams line, expanded); list each contract adaptation (each one is also a
finding; an adaptation to a gated key -- `approval-routing.yaml` gates `coordinator.yaml`'s `lifecycle`, `routing`,
`standing_authorisation`, `always_ask`, `approvals` and `halts` -- names that gate); give the cross-workspace protocol the programme needs with the
four other workspaces -- Agents in GitHub (a party after R2's gate for whatever surfaces it still holds), CI Reform,
Decision Growth and Feedback Loop; Property Transfer and Cost Optimisation are out unless you find live work of theirs --
including
the retired log's conventions the contract does not carry; and say how the programme
tracks its own work while the rec log it uses is migrated underneath it.

**Q10 QUESTIONS NOT ASKED.** Answer each seed and add at least two of your own:
- N1 Should candidate decisions, `open_questions` and `known_gaps` in the roadmap become work items, decisions, or
  neither?
- N2 What happens to `/orient`, preflight's roadmap and queue sections, and the planning skill's tier-item eligibility
  during and after cutover?
- N3 Must the free-tier local adapter (T4.23 c1-c4) precede, accompany or follow the cloud-adapter migration, given
  Decision 212's conformance-suite and oracle rules?
- N4 What single receipt proves no work was lost before a source is retired?
- N5 Who files work items after the rename -- ci-rca, `rec-autoclose.yml`, scheduled agents, coordinator workers -- and
  in what order do their writers switch?
- N6 Do the CD.45 sunset (2027-01-31) or Decision 197's review_by (2027-03-29) force a decision before R2's gate opens?
  R2's gate has no scheduled date: state your own estimate of when it can open and why. Record any operator decision
  that cannot wait for the gate in `build_sequence.pre_gate_decisions`, never as a plan.
- N7 Which parts of the mechanism, if any, should be adopted from an existing tracker rather than built?

## 8. RUBRIC

Rate every surface on every dimension: `strong | adequate | weak | absent | n/a`. `n/a` is correct and costless where a
dimension does not structurally apply; never manufacture a rating or a finding to fill a cell. Each rating cites
evidence (file:line, item id or empirical sample id).

| Dim | Name | Asks | Serves |
|---|---|---|---|
| VD1 | Design currency | consistent with what was decided and built after it | Q1 |
| VD2 | Data-model soundness | grain, identity, history, edges, criteria | Q2, Q5, Q7 |
| VD3 | Port and boundary conformance | mechanism vs data, port, conformance suite, closed verbs | Q3 |
| VD4 | Migration safety | reversibility, reconciliation, no silent loss | Q2, Q6 |
| VD5 | Consumer containment | blast radius of change across readers and writers | Q6, Q8 |
| VD6 | Plannability | decomposes into single-outcome, disjoint-file plans | Q4, Q8 |
| VD7 | Governance readiness | Decisions, CDs, items and gates in place | Q1, Q3, Q4 |
| VD8 | Coordination operability | the coordinator can drive, observe and recover it | Q9 |
| VD9 | Selection soundness | ready frontier, admission and ranking are sound | Q2, Q5, Q7 |

## 9. DEEP-DIVES

- DD-A Queue trace (feeds Q5, Q7). Trace the rec-curator ranking output (prompt section "Rank Open Recs into Priority
  Queue") to the producer path in `scripts/s3_log_store.py`, the writer's dormant refusal, `priority_queue_current`,
  `scripts/preflight/priority_queue.py`, and `/orient`'s use of it; then trace T4.1's `pick_rec` admission criterion's
  inputs (relevance, `automatable`). State where each judgment and each deterministic step sits today and in your Q5
  answer.
- DD-B Consumer census and cutover (feeds Q6, Q8). Classify the census files (Section 5 step 5) into readers vs writers
  and by switch kind (read path, write path, vocabulary only, test fixture). You may classify by sampling: read at most
  15 files in full; classify the rest of the Python, `.claude/` and workflow subsets by `git grep -n` context lines
  (documentation hits are vocabulary-only and need no per-file classification). Produce the cutover order from it.
- DD-C Programme on the coordinator (feeds Q9). Walk one plan from your sequence through `coordinator.yaml`'s lifecycle
  (intake to close_out) and its halts, liveness and cross_workspace rules; list every friction where the contract
  assumes a per-plan scope, a rec-only world or a single workspace.
- DD-D Field derivation trace (feeds Q7). Trace `risk` and `automatable` from `scripts/ops_portal/risk_scoring.py`
  through the write path to every reader the census finds; state what each reader does with the value.

## 10. GROUNDING MAP

This map spends your cognition on judgment, not grep. Every anchor was read at compose time; verify before relying on
it (Section 4, Trust nothing). Facts carry no verdicts.

### 10.1 Design corpus (S1)

- `docs/DECISIONS.md:7354` Decision 197 header (Decided 2026-09-20). Clauses at `:7379`-`:7386`: cl.1 mechanism ships,
  data never ships; cl.2 storage port, local adapter a file catalog, cloud adapter DuckLake-on-Neon, "T4.23 is that
  port's tracked local-adapter item"; cl.3 the three tables, `kind`, both id schemes "type-prefixed and never
  renumbered", criteria subsume rec `acceptance`, tier `exit_criteria` and plan `verification_plan` steps, "A plan is
  never a `work_items` kind", merge keys settled by the clause-8 migration; cl.4 taxonomy never columns; cl.5 edges
  authored at merge; cl.6 `pick_work_item` kind-generic, "T4.3's rec-shaped exit criteria are amended accordingly";
  cl.7 rename with the model, "323 files reference the verbs today"; cl.8 "Design now, migrate once post-MVP".
- `docs/DECISIONS.md:7393`, `:7396`, `:7399` reversal conditions `two-shapes-after-all`,
  `executor-needs-tier-items-pre-mvp`, `merge-authored-edges-lossy`; `:7390` review_by 2027-03-29. Below the stanza:
  annotations from Decisions 200 and 212, the criterion-shape audit amendment (verdicts Q1-Q4), a 2026-09-28 update
  (Decision 205: the implementation merge writes edges), and a 2026-11-03 update (Decision 244).
- `docs/DECISIONS.md:4285` Decision 241 (2026-11-02). `:4308` "Design now, build post-MVP (Decision 197 cl.8)."
  `:4309` cl.1 engine owns "the ready frontier, admission, priority, per-epic WIP, ..."; `:4310` cl.2 coordinator step
  "invoked only for an event that maps to no transition, a tie the order cannot break, or a human message"; `:4312`
  cl.4 notes as append-only `work_item_notes` events, "Events land in the one loop record journal (Decision 221 cl.7)";
  `:4313` cl.5 streams are epics; `:4315` cl.7 similarity at filing; `:4332` coverage owners (cl.4 T4.23; cl.5 T4.23,
  T4.3).
- `docs/DECISIONS.md:3829` Decision 247. `:3871` cl.3 decomposition into child work items "Until the work-item store
  (T4.23) and plan_agent (T4.31) exist, a planning session files child recs or atomic IMPLEMENTATION plans instead";
  `:3877` cl.4 inherited approval.
- `docs/DECISIONS.md:13272` Decision 93; `:13294` forbids any live item of this repository's roadmap (status
  `not_started` or `in_progress`) to `depend_on` a `deferred_post_mvp` item.
- `docs/DECISIONS.md:5` Decision 296 (2026-12-01); `:64` cl.8 "Tier B in the MVP".
- `docs/DECISIONS.md:13498` Decision 87 cl.6 "Plans and recs remain distinct grains".
- Other headers to check in Q1: 84 (`:13592`), 200 (`:7209`), 205 (`:6730`), 210 (`:6393`), 212 (`:6271`), 215
  (`:6139`), 221 (`:5795`), 229 (`:5142`), 232 (`:4934`; cl.5 dependency map at `:4962`), 252 (`:3410`), 253
  (`:3329`), 268 (`:2397`), 284 (`:1002`), 292 (`:352`), 294 (`:184`), 295 (`:99`).
- `docs/ROADMAP-PLATFORM.yaml:1747` CD.45, `state: pending`, amends Decision 197 cl.8 for one pilot fixture "a one-off,
  never precedent"; affects T4.23, T4.24, T3.3, T3.4, T2.36, T3.20.
- `docs/work-item-pilot/telemetry-feedback-loop.yaml` lines 1-13: fixture header (`status: provisional_v0`,
  `item_count_cap: 12`, sunset `first_of: [criterion_met T4.23:c6, review_on 2027-01-31]`, "never delete",
  `edges_disposition: pilot_only`). Top-level lists: 10 `work_items`, 30 `work_item_criteria`, 16 `work_item_edges`.
  Last commit 2026-10-05. Evaluator: `scripts/checks/roadmap/validate_work_item_pilot.py`; model
  `scripts/checks/roadmap/_work_item_pilot_model.py:46` `EdgeKind = Literal["depends_on", "part_of"]`.
- `docs/plans/PLAN-work-graph-edge-model.yaml:13` `implementation_declared: false`; `:38` "New Decision 232 (seven
  clauses ...)"; intent: edge-state events (proposed / confirmed / retracted), a closed vocabulary, typed target refs,
  twelve graph read verbs (`ready_set`, `blockers_of`, ... `longest_open_chain`) joining `work_item_storage` as
  provisional, T4.23 gaining c17-c19. Commits: `baa3ba59` approved plan (#1596), `7042ba3a` and `f7dc6fea` scope
  amendments. `docs/contracts/work-item-edges.yaml` is absent from the tree.
- `audits/criterion-shape-forks-9d25d918.yaml` and `.md`: verdicts Q1 b-admitted-once, Q2 drop-the-field, Q3
  pin-at-migration-time, Q4 two-tables-evidence-journal; findings CSF-01..CSF-08 routed to T4.23 c8-c14, T3.7, T4.5 c8.

### 10.2 Rec log (S2)

- `docs/contracts/ops_recommendations.yaml:558` `table_class: SCD2`; `:568` `merge_key: id`; `:109` priority; `:182`
  automatable ("Derived from capabilities.yaml maturity ceiling ... Derivation deferred to T2.31", `realized: false`);
  `:210` risk (radon + coverage, `realized: false`); `:332` dependencies.
- Live counts at compose time (re-derive with `count_by_status`, `open_recs_tally`; they move): open 2,533 rising to
  2,541 during composition; closed 1,772; declined 101; superseded 217; open aging >30 days 1,746; open non-automatable
  2,297 rising to 2,305.
- `scripts/ops_data_portal.py` (622 lines) is the facade; `scripts/ops_portal/` holds `risk_scoring.py`,
  `write_validators.py`, `writer_transport.py` and others. Writer/reader Lambdas: `src/lambdas/ducklake_writer/handler.py`,
  `src/lambdas/ducklake_reader/handler.py`; named reads `src/common/ducklake_named_reads.py`.
- `docs/contracts/decision-entry.yaml:426` `work_item:` routing row: "recs are the DESTINATION form and the roadmap the
  BOOTSTRAP that recs supersede". rec-3960 (open, High) part (2) owns its rewording.
- `.github/workflows/rec-autoclose.yml` closes recs named by a squash-merge's `Resolves:` trailer.

### 10.3 Roadmap (S3)

- `docs/ROADMAP-PLATFORM.yaml`: 9,254 lines; top-level keys `document, north_star, cost_projection,
  rebuild_vs_refactor, foundation_already_shipped, candidate_decisions, tier_items, cross_tier_gates, open_questions,
  known_gaps`; 191 `tier_items` (complete 104, deferred_post_mvp 36, not_started 26, in_progress 15, reserved 10; 97
  carry `archived`), 646 exit criteria; 50 candidate decisions (ratified 25, pending 21, superseded 4).
  `docs/ROADMAP-PLATFORM-ARCHIVE.yaml`: 2,405 lines (Decision 227), top-level keys `archive_of, tier_items`; its 97
  `tier_items` carry 386 exit criteria (the live-file stubs carry none; T14). The 10,000-line ceiling is Decisions 114/147;
  `config/structural_size_budgets.yaml:140-148` records the class treatment.
- `document.agent_instructions` defines eligibility (status, `depends_on`, `start_edges`); computed by
  `scripts/platform_roadmap_state.py:186` `eligible_items()`.
- rec-3660 (open): bare-string criteria pin mapping; its 2026-09-26 addendum: "bare ids are pinned by a reviewed
  mapping at the Decision 197 clause-8 migration (T4.23:c13)".
- rec-5049 (open, XS): carry `start_edges` into the edge vocabulary "before T4.23's clause-8 walk"; names
  `docs/contracts/work-item-edges.yaml` as its file.

### 10.4 Target-store forward work (S4)

- `docs/ROADMAP-PLATFORM.yaml:7665` T4.23, `deferred_post_mvp`, `depends_on: []`, name "Ops-data local adapter --
  in-process named-verb transport and local DuckLake catalog". c1-c4 local adapter; `:7698` c6 "the local catalog
  carries the work_items / work_item_criteria / work_item_edges target model ... once the clause-8 migration lands";
  c8-c12 audit-derived criterion/evidence/quarantine forward work; `:7719` c13 merge key; `:7722` c14 walk inputs;
  `:7728` c16 conformance suites ("work_item_storage's [verbs] stay provisional until a ratified Decision names Decision
  197 clause 7's renamed verbs"); `:7731` c20 notes and wake; `:7734` c21 similarity at filing. No c17-c19.
- `docs/contracts/ports.yaml:160` `work_item_storage`: `required_verbs: [file_rec, update_rec, pick_work_item]`,
  `verbs_status: provisional`, adapters `ducklake_local` (pending, T4.23:c5) and `ducklake` (implemented,
  `scripts/ops_data_portal.py`), oracle pending, conformance suite pending (T4.23:c16). `:291` PC-04 coupling accepted
  (Decision 84). The file is 367 lines and about 36.7 KB against its class limits of 500 effective lines and 49,152
  bytes (`config/structural_size_budgets.yaml`); commit `bf71c4d5` (#2689, `Resolves: rec-5274`) already moved the
  structural assumptions out to `docs/contracts/structural-assumptions.yaml`, though the store still showed rec-5274
  open at compose time.
- `docs/ROADMAP-PLATFORM.yaml:6166` T4.3 (not_started; depends on T2.26, T0.7a, T0.8): c1 producer writes via the
  writer; c2 "A produced work item of kind rec is visible via the priority_queue_current named read"; c4 kind-generic;
  c6 `docs/contracts/ops_priority_queue.yaml` row rules before first write.
- `:6311` T4.5 (deferred; c8 `closes_criteria` projection); `:7744` T4.24 (deferred; depends on T4.22, T4.23, T4.40);
  `:8368` T4.33 (deferred); `:8468` T4.35 (deferred; c4 reads "the work_item_storage graph read verbs, which
  docs/contracts/ports.yaml does not list today"); `:8512` T4.37 coordinator step (deferred; depends on T4.1, T4.10a,
  T4.23).
- Recs tagged `t4-23` (8): rec-4105, rec-4106 (open, Low, "Not actionable until T4.23 reactivates"), rec-5049, rec-5711
  (closed), rec-5712, rec-5713, rec-5714, rec-5715. rec-5713: "record ownership as append-only events with a workspace
  registry"; rec-5714 and rec-5715 depend on it.
- rec-5077 (open): "Design the loop record journal's writer".

### 10.5 Coordinator template (S5)

- `docs/contracts/coordinator.yaml`: `:14` `status: draft`, contract_version 5; `:37` terms (coordinator, worker,
  workspace, standing_instructions, memory, shared_store, self_wake, decision_prompt); `:74` roles (planning_worker most
  capable model high effort; build_worker mid-tier medium; fix_worker; advisor); `:97` lifecycle steps intake -> plan ->
  presentation -> write_the_plan -> critique -> plan_pr -> handoff -> build -> close_out; `:116` split_rule; `:164`
  standing_authorisation; `:170` always_ask; `:225` liveness (watcher `operator_gated`); `:251`
  coordinator_operations (`:252` parallelism "disjoint files and no dependency"); `:283` cross_workspace (`:284`
  makeshift: "Successor: rec-5713, ownership on the T4.23 work-item tables"); `:344` templates (`:361` goal, `:365`
  standing_instructions, `:372` memory_seed, `:377` day_one).
- `docs/contracts/coordinator-harness-claude-projects.yaml`: `:36` facts (verified dates 2026-10-29 to 2026-11-06,
  including "Each thread pays about 86k tokens of startup context"), `:55` day_one.
- `scripts/session/coordinator_copy.py` writes the generated shared-store copy.
- `docs/contracts/approval-routing.yaml:55` `yaml_keys`: `:56` gates `docs/contracts/coordinator.yaml` keys
  `[lifecycle, routing, standing_authorisation, always_ask, approvals, halts]`; `:64` gates
  `config/agent/executor/capabilities.yaml` `[boundary_patterns]` (appending an entry is exempt, `:75`).
- rec-4999 (open): make the playbook adoptable by projects on other repositories.

### 10.6 Priority queue and pick surface (S6)

- `config/lambda/ducklake/field_semantics.yaml:1719` `ops_priority_queue`: `status: dormant`, `write_boundary: dormant`,
  `merge_key: rec_id`, history/current tables, partition calendar triple / `bucket(8, rec_id)`; columns `ulid, rec_id,
  queue_run_id, rank, mode, compound_with, gates, created_timestamp, last_updated_timestamp`.
- `src/common/ducklake_named_reads.py:309` `priority_queue_current` over `ops_priority_queue`; it returned 0 rows at
  compose time. Dormant-table lists: `scripts/ducklake_smoke/lambda_ops_gates.py:122`,
  `scripts/schema_to_field_semantics.py:80`.
- `.github/prompts/scheduled/rec-curator.prompt.md:70` "### 4. Rank Open Recs into Priority Queue"; it emits
  `priority-queue-entry` findings. All scheduled agents are disabled; T4.12 (`:6754`, deferred) re-enables them;
  `scripts/s3_log_store.py` is the producer flow T4.3 repoints.
- `scripts/preflight/priority_queue.py` shapes `{rank, rec_id, rationale, north_star_impact}` for preflight.
- `docs/ROADMAP-PLATFORM.yaml:5892` T4.1 (not_started) carries a bare criterion: "pick_rec admission predicate enforced
  (not merely poll priority queue): a rec is admitted for autonomous execution only when its T3.8 relevance verdict ==
  relevant (CD.36 / Decision 103), automatable == true, and its risk is within the current T4.4 autonomy-gate ceiling
  (Decision 92 ratchet), AND none of its targets match the Decision 117 boundary_patterns SSOT
  (config/agent/executor/capabilities.yaml); ... a boundary_patterns hit re-routes the rec to the human path".

### 10.7 Field derivation (Q7)

- `scripts/ops_portal/risk_scoring.py`: `:25` `_COVERAGE_XML = ROOT / "coverage.xml"`; `:26` `_CAPABILITIES_YAML = ROOT /
  "config" / "agent" / "executor" / "capabilities.yaml"`; `_compute_risk_score` R = (C * S) / M with M = coverage
  line-rate + 0.1, or 0.1 when coverage is absent; `:68` `compute_risk` thresholds 5 / 15; `:96` `compute_automatable`
  "NOT in boundary AND R <= maturity_ceiling"; `:113` `_derive_computed_fields` overrides caller risk with the formula.
- `coverage.xml` does not exist in the working tree at compose time. `config/agent/executor/capabilities.yaml:146`
  `maturity_ceiling: 1.0`. rec-5919 (open): re-home that file out of the retired executor's config directory.
- `docs/ROADMAP-PLATFORM.yaml:4146` T2.29 (in_progress): c3 automatable recompute on a `maturity_ceiling` change with a
  one-off backfill; c4 no silent degraded values when radon/coverage are unavailable; c8 derivation blocks
  `realized: true`.
- rec-4279 (open, High): write-time anchor validation, stale-anchor repair ("241 of 1,515 open anchors are missing at
  HEAD", measured 2026-10-12), "Re-derive risk and automatable on every re-anchor".

### 10.8 Concurrent workspaces (R2, R6)

Source: the retired coordinator log, public issue #1963 (title "Coordinator log", open, 292 comments, 2026-11-11 to
2026-12-02), plus live `recs_by_tag` counts and roadmap statuses verified at compose time. Comment references are
`#issuecomment-<id>`.

- Agents in GitHub (`ws-agents-in-github`; 73 open tagged recs at compose time). Remit: move code_reviewer,
  decision_scout and plan_critic onto GitHub Actions and align interactive sessions (#issuecomment-6801051660). T4.28,
  T4.29, T4.30 `not_started`; T4.32 in_progress. Open recs touch `pick_rec`/ci-rca lifecycle (rec-5864), `/orient`
  (rec-5863), plan schema and `validate_merge_step` (rec-5854), `.claude/commands/{plan,implement}.md`. Per the log, it
  added `recs_by_tag` (rec-5700) and the ws-tag convention (rec-5711).
- Decision Growth (`ws-decision-growth`; about 40 open tagged recs). Remit: the contract-first governance retrospective,
  Decision-chain consolidations, then the release-boundary work at the operator's request (#issuecomment-7132112924).
  T4.40 in_progress. Open recs touch `docs/ROADMAP-PLATFORM.yaml` (rec-5916), `docs/contracts/ports.yaml` (rec-5817),
  `scripts/paths/` (rec-5908), `scripts/decisions_md.py` (rec-5823), `validate.py` (rec-5820),
  `config/agent/executor/capabilities.yaml` (rec-5919).
- CI Reform (`ws-ci-reform`; 2 open tagged recs). Remit inferred from its claims: the SIT decision and restore work,
  Decisions 252 and 253 (#issuecomment-6801158621); ownership of the dedup-probe workflow and rec-4913/rec-4914
  (#issuecomment-6930596571); the full-tier batching builds it took over (#issuecomment-7064376785); and schedule
  consolidation (rec-5113, by its `ws-ci-reform` tag). Roadmap: T2.57 (SIT tier) in_progress, T2.58 (promotion train)
  not_started, T1.13 in_progress.
- Feedback Loop (no rec carries `ws-feedback-loop`). Remit: "finish the remaining telemetry prerequisites, then build
  the telemetry feedback loop (roadmap T3.3, T3.4)" (#issuecomment-6800974875). Slowed at the operator's request
  (#issuecomment-7105570111). T3.3 and T3.4 not_started. The CD.45 pilot fixture's subject is this loop's design.
- The log's issue body names five projects (Feedback Loop, Agents in GitHub, CI Reform, Property Transfer, Cost
  Optimisation); the last two never posted; Decision Growth joined later.
- Conventions used in the log that `coordinator.yaml` does not carry: one comment per entry, headed with the posting
  project's name and a UTC timestamp; append-only, with corrections as new entries (the contract's own
  `coordinator_operations.corrections` instead corrects in place with strike-through); `[verified]`/`[reported]`/
  `[inferred]` markers on claims; "whichever builds second rebases", generated files regenerated never hand-merged;
  "Only one merged-but-unapplied bootstrap change at a time" (#issuecomment-6829165037); a request that others not start
  parallel fixes to reds a workspace has claimed (#issuecomment-7190662505); posting before merging an edit to a
  Decision that other workspaces' plans cite, because those plans need a re-scout (#issuecomment-6948697781).
- Conventions the contract carries in part: claiming (a red included, since a ci_rca red is a rec) is a `ws-` tag
  claim with a read-back (`cross_workspace.claim`, `coordinator.yaml:299`), a worker reads other workspaces' tags before
  starting (`overlap`, `:311`), and "a build's pre-merge file-edit notice" goes to the notice channel
  (`non_rec_notices`, `:315`); none of these names the no-parallel-fix rule or the Decision re-scout notice.

### 10.9 Release, packaging and infrastructure context

- `docs/DECISIONS.md:352` Decision 292: one `ontheloop` distribution built from `packages/ontheloop-py/`, shipping code
  moved one package per change. `packages/ontheloop-py/src/ontheloop/` holds only `__init__.py`.
- `audits/release-boundary-79f93f087.yaml:631` classifies `scripts/ops_portal/` and `scripts/ops_data_portal.py`
  `core_engine` ("the work-item mechanism's portal verbs, Decision 197 clause 1") and, at `:643`, `platform_roadmap.py`
  `repository_only` ("data that never ships, Decision 197 clauses 1 and 4").
- Decision 253 (`:3329`): catalog moves to RDS PostgreSQL, SIT born on it, PROD follows. Decision 252 (`:3410`): merges
  deploy to SIT; PROD receives the identical artifact behind one human gate; data flows PROD to SIT only.
- `docs/contracts/data-modeling-standard.yaml:353` `design_time_walk` (step 0 existence check; step 8 advice consult for
  a new table).
- `docs/contracts/git-ops.yaml:500` `extra_destination_prefixes: ["audit/"]`.

### 10.10 Consumer census (compose-time values; re-derive per Section 5 step 5)

- `file_rec`/`update_rec`: 635 files repository-wide excluding this prompt file; 43 non-test Python files under
  `scripts/` and `src/`.
- Read side: `ops_recommendations` in 381 files repository-wide (380 excluding this prompt file), 49 non-test Python
  files under `scripts/` and `src/`;
  the rec read verbs in 31 non-test Python files under `scripts/` and `src/` and 4 `.claude/` files.
- `ROADMAP-PLATFORM`: 41 non-test Python files under `scripts/`, `src/`, `packages/`; 83 test files; 10 `.claude/`
  files (with `tier_item`).
- Workflows naming the roadmap, `rec-autoclose` or `Resolves:`: `ci.yml`, `ci-rca.yml`, `rec-autoclose.yml`,
  `terraform-drift.yml`.

## 11. EMPIRICAL PASS

Every sample is read-only and in memory; never write to any store. Tag every finding `evidence_kind: static` (read from
files) or `observed` (from a sample below). At equal severity, observed findings outrank static ones in
`top_improvements`. Record each sample in `empirical_samples`.

- E1 Rec dry-map -- at most 15 recs, do NOT exceed: rec-161, rec-2500, rec-2865, rec-3660, rec-3960, rec-4105,
  rec-4106, rec-4279, rec-5049, rec-5113, rec-5713, rec-5714, rec-5854, rec-5906, rec-5919 (one `recs_by_ids` call).
  Map each onto Decision 197 cl.3 in memory: one `work_items` row (kind, which fields fit, which have no home),
  criterion rows from `acceptance`, edge rows from `dependencies`. Counterfactual per rec: "if `kind` were the only
  discriminator, which of this rec's required fields would be null for an epic-kind row, and would the criteria table
  absorb them?" -- the `two-shapes-after-all` test. Stored values at compose time (the degraded-path input, Section 5
  step 3; all 15 were open). On the degraded path the table has no `acceptance` text: skip criterion-row mapping for E1,
  record that, and run the counterfactual on the fields shown:

  | rec | source | priority | effort | risk | automatable | file | dependencies |
  |---|---|---|---|---|---|---|---|
  | rec-161 | brainstorm | Medium | M | medium | false | `.github/prompts/scheduled/data-source-discovery.prompt.md` | [] |
  | rec-2500 | planning | Low | XS | low | true | `docs/INTENT-ci-rca-methodology.md` | null |
  | rec-2865 | planning | High | S | low | false | `AGENTS.md` | [] |
  | rec-3660 | planning | Medium | L | high | false | `scripts/checks/roadmap/validate_platform_roadmap.py` | [] |
  | rec-3960 | manual | High | M | medium | false | `docs/ROADMAP-PLATFORM.yaml` | [] |
  | rec-4105 | manual | Low | S | low | false | `docs/contracts/work_item_criteria.yaml` | null |
  | rec-4106 | manual | Low | S | low | false | `docs/contracts/work_item_criterion_evidence.yaml` | [rec-4105] |
  | rec-4279 | planning | High | L | high | false | `scripts/ops_portal/write_validators.py` | [rec-4235] |
  | rec-5049 | planning | Low | XS | low | true | `docs/contracts/work-item-edges.yaml` | null |
  | rec-5113 | manual | Medium | L | high | false | `config/lambda/scheduled_workflow_dispatcher/schedules.yaml` | [rec-4233, rec-5126] |
  | rec-5713 | planning | Low | M | medium | false | `docs/contracts/work-item-ownership.yaml` | [rec-5711] |
  | rec-5714 | planning | Low | M | medium | false | `scripts/ci_rca/owner.py` | [rec-5713, rec-5712] |
  | rec-5854 | planning | High | M | high | false | `scripts/checks/verification/validate_merge_step.py` | [rec-5851, rec-5862] |
  | rec-5906 | ci_rca | Critical | XS | low | false | `docs/plans/PLAN-plan-critic-calibration.yaml` | null |
  | rec-5919 | planning | Low | M | medium | false | `config/agent/executor/capabilities.yaml` | [rec-5902] |
- E2 Tier-item dry-map -- at most 10 items, do NOT exceed: T4.23, T4.3, T4.32 (has `start_edges`), T4.2, T3.4, T2.29,
  T4.12 (letter criterion ids cA-cH, with cH listed before cG), T1.5, T4.40, and one archived item (your pick; name it;
  read its full record in the archive file, T14). Plus all 10 pilot
  items (read-only). Same mapping and counterfactual; also: which roadmap fields (`start_edges`, `files_in_scope`,
  `related_decisions`, `effort`, `strategic`, `note`) have a home in the target model?
- E3 Edge provenance -- the 10 most recently added plan files that HAVE an implementation merge, do NOT exceed: walk
  `git log --diff-filter=A --format= --name-only -- 'docs/plans/PLAN-*.yaml'` newest first, skip any plan with no
  implementation merge (defined below), and stop at 10 matched plans or after examining 40 files. For each, compare plan-declared edges (`bundled_recommendations`,
  `followon_recs`, any `closes_criteria`) with the `Resolves:` trailers of its IMPLEMENTATION merge: for
  `PLAN-<slug>.yaml`, list `git log origin/main --reverse --format='%h %s' -F --grep="(<slug>"` (oldest first). The
  plan merge is the first commit whose subject starts with `plan(`; the implementation merge is the FIRST later commit
  whose subject does not start with `plan(` (later follow-up commits are not it). Count only subjects whose
  parenthesised scope names exactly `<slug>`, alone or in a comma list, not a longer slug it prefixes. The plan merge
  writes no edges (Decision 197's 2026-09-28 update). Read the implementation merge's body with
  `git log -1 --format=%B <sha>`. IF `git rev-parse --is-shallow-repository` prints `true`, run
  `git fetch --deepen=500 origin main` once first. Skip a plan file that no longer exists at the base. Record how many
  files you examined and skipped. Counterfactual: "if only the merge trailer were recorded, which declared edge would be lost?" -- the
  `merge-authored-edges-lossy` test.
- E4 Field recomputation -- for the open recs in E1 (at most 15), call the derivation functions read-only:
  `bin/venv-python -c "from scripts.ops_portal.risk_scoring import compute_risk, compute_automatable; print(compute_risk('<file>','<effort>'), compute_automatable('<file>','<effort>'))"`
  and compare with the stored values. IF a rec's `file` is null, missing at HEAD, or not a string, or the call raises,
  record `not-computable` with the reason for that rec and continue. Note whether `coverage.xml` was present (it is not
  expected to be). Counterfactual:
  "would `automatable` read true for any rec under any plausible coverage value, given `maturity_ceiling: 1.0`?"
- E5 Queue read -- one `priority_queue_current` call and one `ci_rca_open` call; record row counts.

## 12. METHOD

- P1 Read: Sections 1-4, then the S1 corpus (Decisions 197, 241, 247 in full; CD.45; the edge-model plan intent; the
  criterion-shape audit `.md`), then `coordinator.yaml` in full.
- P2 Trace: S2, S3, S6 code paths named in Section 10; the census (Section 5 step 5).
- P3 Deep-dives DD-A, DD-B and DD-D (DD-C runs in P8).
- P4 Empirical pass E1-E5.
- P5 Q1 (currency), then Q5 and Q7 (they shape the model), then Q2 (it rates your Q5 answer), then a PROVISIONAL Q8
  sequence (phases and plan ids only), then Q3, Q4 and Q6 against it (Q3's `delivered_by` and `unblocks`, Q4's
  instrument).
- P6 Rate the rubric.
- P7 Dedup every finding (Section 13).
- P8 Synthesize LAST: finalise Q8's build sequence, run DD-C against it (fold any plan DD-C shows the coordinator needs
  back into the sequence), update Q3's links, then Q9 coordinator kit, Q10, final classification (Section 2), severity,
  maturity, summary, report.

## 13. DEDUP DISCIPLINE

Before filing any finding, search the ownership surfaces: the roadmap (tier items, criteria, candidate decisions, via
the Section 5 step 4 projection or `grep -n`), `docs/DECISIONS.md` (`grep -n "^## Decision"` and term searches), and the
recs (`scripts.recs_related` with your terms; `recs_by_tag` for `t4-23`, `decision-197`, and any tag you find). Record
`dedup_search_terms` and `dedup_hit_count` (owning hits only) on the finding. A hit means a sufficiency judgment
(`planned-insufficient` / `planned-unbuilt`) or a `rejected_candidates` entry, never a fresh discovery. A `novel`
finding with no recorded negative search is `confidence: HYPOTHESIS`; for a `planned-*` finding the recorded owning hit
is its dedup record. Prior audits that own nearby ground: `audits/criterion-shape-forks-9d25d918`,
`audits/release-boundary-79f93f087`, `audits/platform-roadmap-mvp-triage-7d57a0d`, `audits/executor-roadmap-review-7d57a0d`,
`audits/loop-spec-adoption-4d8bac4a`, `audits/planning-workflow-scaling-369a963a`.

Deliberate constraints -- DO NOT FLAG as defects. You may recommend re-deciding one of the Decision-backed constraints
below, with evidence, in a finding of `change_type: rescope`, classification `novel`, whose `roadmap_crossref.note`
begins "re-decision recommendation" and names the Decision and the evidence; the constraint itself is never "the
defect", and such findings are left out of maturity counts (Section 15). Operator rulings R1-R6 are binding for this
audit and are never the subject of a finding:

- A plan is never a work item; plans live in git (Decision 197 cl.3, Decision 87 cl.6, Decision 205).
- Taxonomy (tiers, V-tiers, `source: ci_rca`) is never a column (Decision 197 cl.4).
- Edges are written by the implementation merge, never by plan declaration alone (Decision 197 cl.5 with its
  2026-09-28 update).
- Closed named verbs, no caller SQL, writer-allocated ids (Decision 84 I-2/I-3; Decision 284).
- No local recommendations cache (Decision 215).
- No per-tier roadmap split (Decisions 110, 114, 147).
- The mechanism ships; this operator's rows never ship (Decision 197 cl.1).
- The 500-SLOC per-file budget; decompose, do not raise (Decision 128).
- No standing prose-architecture docs (Decision 86).
- The interim coordinator dispatches only operator-chosen items, never the queue (Decision 229 cl.1).
- STRATEGIC plans are shelved (Decision 247).
- Gated wording is approved on GitHub (Decisions 246, 279).
- Agents never run `terraform apply`; deploys take the governed channel (Decision 283).

## 14. OUTPUT

Two files, both under `audits/`, named per Section 5 step 1c.

### 14.1 The YAML (`audits/work-item-system-build-plan-<sha>.yaml`)

Top-level key `audit:` with exactly these keys K01-K15, in this order. Enums are pinned inline.

```yaml
audit:
  meta:                                    # K01
    audited_commit: <short sha>
    base_branch: main                      # "HEAD" on Section 5 step 1b's local-HEAD path
    model: <your self-reported model name, free text>
    methodology_version: 1
    scope_surfaces: [S1, S2, S3, S4, S5, S6]
    degraded_dedup: false
    degraded_rec_reads: false
    web_unavailable: false
    contract_notes: ""
    stale_anchors: []                      # [{anchor, expected, found}]
  question_answers:                        # K02 -- one entry per Q1..Q10, in order
    - {q: Q1, verdict: current|current-with-amendments|needs-re-decision, basis: [<finding ids>], prose: ""}
    - {q: Q2, verdict: sufficient|partial|insufficient, basis: [], prose: "",
       external_checklist: [{property: X01, rating: met|partial|missed, contested: false, evidence: ""}],   # X01..X14, all fourteen
       emerging_practices: [{practice: "", source_url: "", relevance: ""}]}
    - {q: Q3, verdict: not-ready|ready-now|ready-after-named-prerequisites, basis: [], prose: ""}
    - {q: Q4, verdict: full-model-now|staged-slice-now|design-only-now|keep-post-mvp|other-argued, basis: [], prose: "",
       slice: "", governing_instrument: "", instrument_clauses: []}
    - {q: Q5, verdict: derived-view|ranked-snapshot-table|hybrid-view-plus-ranking-events|other-argued, basis: [], prose: ""}
    - {q: Q6, verdict: strangler-dual-read|shadow-then-cutover|big-bang|other-argued, basis: [], prose: ""}
    - {q: Q7, verdict: sufficient|partial|insufficient, basis: [], prose: ""}
    - {q: Q8, verdict: sequence-ready|sequence-ready-with-open-forks|not-sequenceable, basis: [], prose: ""}
    - {q: Q9, verdict: fit-as-written|fit-with-adaptations|unfit, basis: [], prose: ""}
    - {q: Q10, answers: [{question: "N1: <seed text, or your own question>", answer: "", basis: []}]}   # N1..N7 plus at least two of yours
  design_currency:                         # K03 -- Q1's system of record
    - {ref: "dec-197#1", verdict: holds|holds-with-amendment|superseded-in-effect|needs-re-decision,
       changed_by: [<decision/CD/plan/item ids>], what_changed: "", consequence: "", finding_ids: []}
    # one entry each: dec-197#1..#8, dec-241#1 (frontier/admission/priority part), dec-241#4, dec-241#5, dec-241#7, dec-247#3
  prerequisites:                           # K04 -- Q3's system of record
    - {id: REQ-01, title: "", kind: governance|design|technical|data|harness|portfolio,
       verdict: blocking-before-start|blocking-before-cutover|parallel|not-needed,
       owner: "<item/criterion/rec id, or new>", delivered_by: [<item/criterion/rec, WP or PG ids; [] if undeliverable>],
       due_by: "<YYYY-MM-DD or null>", evidence: "", unblocks: [<WP ids that need it>], effort: XS|S|M|L, finding_ids: []}
  queue_design:                            # K05 -- Q5's system of record
    verdict: <Q5 enum>
    tables: [{table: "", grain: "one row per ___", merge_key: "", write_mode: SCD2|append_only|derived_read,
              partition: "", needs_step8_consult: false}]   # every table or named read the choice keeps or adds;
                                           # derived_read marks a named read with no stored rows (not a data-modeling write mode)
    judgment_inputs: ""
    ops_priority_queue_fate: [{column: "", fate: keep|move|retire|derive, note: ""}]
    priority_across_kinds: ""
    admission_inputs: []
    wip: ""
    pick_work_item: ""
    t4_3_disposition: build-as-specified|rescope-onto-work-items|supersede
    t4_3_rationale: ""
    confidence: CONFIRMED|HYPOTHESIS
  migration_plan:                          # K06 -- Q6's system of record
    verdict: <Q6 enum>
    populations:
      - {population: open_recs|terminal_recs|live_tier_items|archived_tier_items|exit_criteria|plan_verification_steps|tier_item_edges|candidate_decisions|open_questions_known_gaps|roadmap_other_sections|pilot_fixture|rec_dependencies|plan_edges|priority_queue|other,
         # tier_item_edges: depends_on and start_edges; roadmap_other_sections: cross_tier_gates, foundation_already_shipped,
         # document.agent_instructions and any other top-level section; other: name it in approach
         approach: "", id_mapping: "", reconciliation_check: "", rollback: ""}
    rename_strategy: ""
    consumer_cutover: [{order: 1, consumer_class: "", files_or_census: "", switch: read|write|vocabulary|fixture, gate: ""}]
    roadmap_git_properties: [{property: pr_diff_review|notice_lane|public_visibility|blame_history, replacement: "", note: ""}]
  field_currency:                          # K07 -- Q7's system of record
    - {table: ops_recommendations|tier_items, field: "", verdict: rederive-deterministic|rederive-judgment|retire|move-to-extension|keep,
       rule: "", inputs: [], owner: "", timing: before-migration|at-migration|after-migration, evidence: "", finding_ids: []}
  build_sequence:                          # K08 -- Q8's system of record
    start_gate: "T4.28, T4.29 and T4.30 status complete (R2)"
    pre_gate_decisions:                    # operator decisions that cannot wait for the gate; never plans, never scheduled work
      - {id: PG-01, decision_needed: "", due_by: "<YYYY-MM-DD or null>", why: "", options: [], recommendation: "",
         carried_out_by: ""}               # who acts on it before the gate: the operator, or another workspace; never this programme
    programme_budget:
      plans_estimate: 0
      worker_sessions_estimate: 0
      calendar_weeks_estimate: 0
      token_cost_note: ""
      operator_load_per_week: ""           # decision prompts and approvals per week, and estimated operator hours
      checkpoints: [{after_phase: PH1, go_no_go_criteria: ""}]
      stop_rule: ""                        # the observable that stops or pauses the programme
    phases:                                # PH1 is the first phase after the gate; phases run to the Decision 197 end state
      - id: PH1
        title: ""
        objective: ""
        mvp_scope: pre-mvp|post-mvp
        gate_in: ""                        # the condition that opens this phase
        exit_evidence: ""                  # the observable that closes the phase
        plans:                             # post-MVP phases: id, title, outcome, depends_on, size, finding_ids, prerequisite_ids only
          - {id: WP-01, title: "", plan_class: governance|build, plan_type: IMPLEMENTATION|REPORT-ONLY, outcome: "",
             depends_on: [], parallel_with: [], files_owned: [], workspace_overlap: [{workspace: "", files: [], resolution: ""}],
             operator_gates: [], verification: "", rollback: "",
             worker: planning|build|fix,   # the worker whose session produces the outcome (coordinator.yaml roles)
             size: XS|S|M,                 # an L-sized plan is split before it enters the sequence
             could_start_earlier: false, finding_ids: [], prerequisite_ids: [<REQ ids this plan delivers>]}
    open_forks: [{fork: "", options: [], recommendation: "", decided_by: operator|advisor|planner}]
  coordinator_kit:                         # K09 -- Q9's system of record
    goal: ""                               # filled from coordinator.yaml templates.goal
    standing_instructions: ""              # filled from templates.standing_instructions (target under 4 KB)
    memory_seed: ""                        # filled from templates.memory_seed; write "the operator", never a personal name
    day_one: []                            # from the contract and the harness profile, adapted
    workstreams: [{name: "", phases: [], owner_role: coordinator|planning_worker|build_worker|fix_worker}]
    contract_adaptations: [{key: "", change: "", why: "", gated: false, finding_id: ""}]   # gated: approval-routing.yaml gates the key
    cross_workspace_protocol: [""]         # one rule per string
    self_tracking_during_migration: ""
  per_surface_assessment:                  # K10
    - {surface: S1, maturity: frontier|strong|solid|nascent, strengths: "", top_gaps: [<finding ids>]}
  rubric_ratings:                          # K11 -- 6 surfaces x 9 dimensions = 54 entries
    - {surface: S1, dimension: VD1, rating: strong|adequate|weak|absent|n/a, evidence: "", note: ""}
  empirical_samples:                       # K12
    - {id: E1-rec-161, kind: E1|E2|E3|E4|E5, subject: "", observation: "", counterfactual_result: ""}   # id: <kind>-<subject id>, e.g. E2-T4.23, E3-<plan slug>, E5-queue, E5-ci-rca
  findings:                                # K13
    - id: WIS-01
      surface: S1|S2|S3|S4|S5|S6|shared
      surfaces_affected: []                # required when surface is shared: the S-ids it affects
      question: Q1..Q10
      dimension: VD1..VD9
      candidate_ids: []                    # C-ids this finding adjudicates; may be empty
      title: ""
      evidence: "file:line|item-id|sample-id"
      evidence_kind: static|observed
      current_behavior: ""
      ideal_behavior: ""
      gap: ""
      compensating_controls_considered: ""
      change_type: add|rescope|enforce|unify|persist|clarify|retune_gate
      proposed_change: ""
      acceptance: ""
      severity: critical|high|medium|low
      severity_rationale: ""
      confidence: CONFIRMED|HYPOTHESIS
      roadmap_crossref: {classification: novel|planned-insufficient|planned-unbuilt, item_ids: [],
                         dedup_search_terms: [], dedup_hit_count: 0, note: ""}
      effort: XS|S|M|L
      depends_on: []                       # finding ids
      sequencing: {build_sequence_plans: [<WP ids; empty if none>], blocked_behind: [<finding, REQ or WP ids>], note: ""}
  rejected_candidates:                     # K14
    - {candidate: "C01 or NC-<short-kebab-slug>", why_dismissed: "", compensating_control: "", control_property_match: "", decision_or_item_id: ""}
  summary:                                 # K15
    total_findings: 0
    novel_count: 0
    planned_insufficient_count: 0
    planned_unbuilt_count: 0
    top_improvements: []                   # finding ids, most important first, at most 7
    highest_leverage_change: WIS-NN        # null only if findings is empty
    verdicts: {Q1: "", Q2: "", Q3: "", Q4: "", Q5: "", Q6: "", Q7: "", Q8: "", Q9: ""}
    maturity: {S1: "", S2: "", S3: "", S4: "", S5: "", S6: ""}
    degraded: []                           # one line per IF-path of this prompt you took, each starting with a token:
                                           # the meta flag name, "stale_anchors", a sample id, or "setup:<step>"; empty if none
```

Invariants (state them nowhere else; obey them here):

- COUNTING INVARIANT: `findings[]` is the SOLE enumerated list of defects and gaps. `total_findings == len(findings) ==
  novel_count + planned_insufficient_count + planned_unbuilt_count`. Fully covered or non-defect candidates live in
  `rejected_candidates`, never in `findings`. `design_currency`, `prerequisites`, `queue_design`, `migration_plan`,
  `field_currency`, `build_sequence`, `coordinator_kit`, `rubric_ratings` and `question_answers` are systems of record
  referenced FROM findings (and referencing them), never re-counted. `top_improvements` and `highest_leverage_change`
  MUST be finding ids.
- Every `contract_adaptations` entry names a `finding_id` that exists. Every build-sequence plan that exists to close a
  finding lists it in `finding_ids`, and that finding's `sequencing.build_sequence_plans` lists the plan back.
- `control_property_match` is REQUIRED whenever a compensating control is the reason for a dismissal: name the
  property the control exercises, where it operates (mechanism or file:line), and why it would FAIL if the defect were
  real.
- Confidence: a finding is CONFIRMED when the behaviour or state it rests on is traced to file:line or an observed
  sample (and, if `novel`, its negative dedup search is recorded); anything less is HYPOTHESIS. `queue_design` is
  CONFIRMED when every fact it rests on is traced that way.
- Candidate coverage: every C01-C27 appears either in at least one finding's `candidate_ids` or in exactly one
  `rejected_candidates` entry, never both.
- No plan in `build_sequence` precedes R2's gate. `could_start_earlier: true` is information only.
  `pre_gate_decisions` holds operator decisions, never plans.
- Degraded paths are read from one place: every `meta` flag that is true (`degraded_dedup`, `degraded_rec_reads`,
  `web_unavailable`) has a `summary.degraded` line starting with its name; a non-empty `stale_anchors` has one starting
  `stale_anchors`; every skipped sample is an `empirical_samples` entry whose `observation` starts `skipped:` and has a
  line starting with its sample id. The PR lede (Section 16 step 5) reads `summary.degraded`.

### 14.2 The report (`audits/work-item-system-build-plan-<sha>.md`)

Prose, at most 1,500 words (`wc -w`). The executive layer a human reads first. Lead with the answer: a five-to-eight
sentence synopsis (whether and how to build, the first slice, the queue answer, what must happen before the gate opens).
Then: a verdict table for Q1-Q9; the build sequence as one line per phase (with its exit evidence); the prerequisites
that block the start; open forks, each with a recommendation; the top improvements; degraded paths taken. Plain words,
no session ids, rec and item numbers each with a short explanation.

## 15. SEVERITY + MATURITY

Assign severity AFTER judgment, by defect class, never inherited from this prompt's framing:

- critical: following the recorded design (S1, S4), or your own `build_sequence` if it were adopted, would lose,
  duplicate or silently corrupt work-item data
  or its history; or would let a consumer pick, rank or admit work from an unverified or diverged store (a
  wrong-but-trusted selection); or would proceed past a human gate (an `always_ask` item, gated wording per
  `docs/contracts/approval-routing.yaml`, or R2's gate) without it.
- high: a weakness that materially raises migration risk or leaves a programme-blocking prerequisite without an owner,
  AND whose compensating controls you judged insufficient.
- medium: a redundancy, ambiguity or inconsistency with a clear fix (stale contract wording, a missing reconciliation
  detail, an unowned residual that blocks nothing).
- low: clarity or wording.

A re-decision recommendation (Section 13) takes the severity of the consequence it prevents, judged by the classes
above; if it only improves clarity, it is low.

A compensating control lowers severity or justifies dismissal ONLY if it PROPERTY-MATCHES: it exercises the same
property AND would fail if the defect were real (apply the counterfactual to the control). A control that cannot catch
the break does neither.

Maturity: compute LAST, per surface, top-down, first match wins. Count the findings whose `surface` is that surface,
plus every `shared` finding whose `surfaces_affected` lists it, excluding re-decision recommendations (Section 13).
- frontier: 0 critical and 0 high findings; and for S1, S4 and S6 additionally no X01-X14 property rated `missed`.
- strong: 0 critical and at most 1 high.
- solid: at most 1 critical.
- nascent: otherwise.
The top rating stays reachable where you argued a property-matched compensating control; this prompt's framing does not
foreclose it.

## 16. COMMIT / PR MECHANICS

1. You are on `audit/work-item-system-build-plan-<sha>` (with any `-rN`) created from `meta.audited_commit` in Section
   5. This prompt is the operator's explicit instruction to create and push that branch; AGENTS.md's harness-branch rule
   governs routine sessions, not this one, and where your harness says to push only to an assigned session branch
   unless given explicit permission, this prompt is that permission for the `audit/` branch.
   `docs/contracts/git-ops.yaml` registers `extra_destination_prefixes: ["audit/"]`. For this session these mechanics
   also supersede AGENTS.md's routine git-ops norms (subscribing to PR activity, squash-merging once CI is green): you
   do neither. IF creating or pushing the branch
   is refused by a hook or the remote, or Section 5 took a no-branch path: keep the commit local (on the detached or
   current checkout if no branch exists), open no PR, and end with a final message naming the local branch (or "no
   branch"), the commit sha, the exact refusal and the `summary:` block.
2. Pre-push gate: the YAML parses
   (`bin/venv-python -c "import yaml,sys; yaml.safe_load(open(sys.argv[1]))" audits/work-item-system-build-plan-<sha>.yaml`);
   K01-K15 are present in order; the counting invariant, candidate coverage and degraded-path invariant hold (check them with a short
   `bin/venv-python -c` over the parsed file); `wc -w` on the `.md` is at most 1,500. Fix any failure inside your two
   files. IF `bin/venv-python` cannot start, push anyway after checking the YAML's structure by eye, and add a
   `setup:pre-push-checks-unrun` line to `summary.degraded`. `validate --pre` is optional and advisory; record any
   unrelated failure in `meta.contract_notes`, never fix it. Harness-instructed commit trailers and PR footers are
   allowed; the confidentiality rule in Section 17 binds the two deliverables' content.
3. `git add` exactly the two deliverables; `git commit -m "audit: work-item system build plan"`, appending any
   attribution trailer lines your harness instructs. Use the session's configured identity and signing; do not
   override the author, do not disable or force signing, do not amend. IF a pre-commit hook rejects the commit, fix the
   cause inside your two files and commit again; never bypass a hook. IF the cause lies outside them: end with the exact
   error, the branch and the `summary:` block.
4. `git push -u origin HEAD` as its own tool call. On a network error retry up to 4 more times. IF it still fails, or
   fails for a non-network reason: open no PR; end with the branch, sha, exact error and `summary:` block.
5. Open the PR (owner `otl-labs`, repo `ontheloop`, base `main`, head your branch, ready for review, NOT draft), title
   `audit: work-item system build plan (S1-S6)`, body = a 2-3 sentence lede (its first sentence states any degraded
   path from `summary.degraded`) plus the `summary:` block in a yaml fence, plus any PR footer your harness instructs.
   Use `mcp__github__create_pull_request` if your harness has it; otherwise write the body to a file OUTSIDE the
   repository tree (your scratch or temp directory) and run
   `gh api repos/otl-labs/ontheloop/pulls -f title="<title>" -f head="<branch>" -f base=main -F draft=false -F body=@<file>`.
   IF both are unavailable or fail: end with the pushed branch, sha, error and the intended title and body. Then END
   THE TURN -- do not poll, do not merge, do not subscribe, do not self-approve. Your final message names the PR number
   and URL and repeats the `summary:` block. The human disposes of the PR.

## 17. GUARDRAILS

- Write boundary (closed list): `audits/work-item-system-build-plan-<sha>.yaml` and `audits/work-item-system-build-plan-<sha>.md`
  (with any `-rN`). Nothing else in the tree is created, modified or deleted. Do not file or update recs, edit
  contracts, the roadmap or Decisions, or open any other PR. Recommendations live in your findings and blocks.
- Read-only everywhere else: no deploys, no Terraform, no writes through `scripts.ops_data_portal`, no GitHub comments.
- Fewer than about 10 surviving findings is a valid result -- state it; do not pad. Precision over volume: one traced
  finding is worth more than five plausible ones.
- Do not restate this prompt's candidates as conclusions; every verdict needs your own trace.
- Stay inside the Section 11 sampling caps and the Section 5 lookup caps.
- Never write secrets, account ids, credentials, e-mail addresses, personal names, harness session or chat message ids,
  or any class listed under `confidential:` in `docs/contracts/public-identity.yaml` into either deliverable; the
  repository is public. Public GitHub URLs (PRs, issues, issue comments, workflow runs) may be cited.
- IF you approach your context or time limit, finish in this priority order and record what you omitted in
  `meta.contract_notes` and `summary.degraded`: (1) candidate coverage; (2) `build_sequence`; (3) `question_answers`;
  (4) `queue_design`, `migration_plan`, `field_currency`; (5) `prerequisites`, `design_currency`; (6) the `.md` report;
  (7) `coordinator_kit`; (8) `rubric_ratings` and `empirical_samples`. Commit and open the PR with what you have.
- Precedence: a hook or harness refusal always wins -- take the named degraded path, record the conflict in
  `meta.contract_notes`, and continue on the nearest compliant path. Where AGENTS.md or a skill's prose conflicts with
  this prompt, this prompt wins for this session (it is the operator's explicit instruction); record the conflict.
