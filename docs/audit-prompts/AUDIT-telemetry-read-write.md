# AUDIT PROMPT: Telemetry reads and writes -- failures, memory, wasted work, headroom, and when a part should be replaced

You are executing this prompt in a fresh session with no other context. It is self-contained. Do not ask clarifying
questions; where something is unclear, take the named degraded path and record it.

## 1. TASK

Judge how agent telemetry is captured, written, stored, tidied and read in this repository: where time, memory and work
go, what would improve it, whether any part should be replaced (the programming language included), and how far each part
is from the point where replacing it becomes the right choice. The evidence has been gathered for you (Section 10). You
spend your effort on judging it, not on collecting more.

The operator set this order of objectives. Rank every improvement by it, and say which objective each one serves:
- O1 Reads and writes that fail or run out of memory.
- O2 Slow reads an agent waits on.
- O3 CI time and agent time spent on telemetry work. A write that succeeds but is slower than it need be counts here.
- O4 Room to grow: how far each part is from the point where it should be replaced.
- O5 Cloud cost, last.
That order ranks improvements. For replacing a part (Q5 and Q6) the operator has said something different: cost is the main
concern and waiting time comes second.

Nothing is off the table, a language rewrite included. Nothing is presumed either: "keep it" and "replace it" are equally
acceptable answers if the evidence carries them.

Questions (full text in Section 7): Q1 where time, memory and bytes go; Q2 what causes each failure, memory failures above
all; Q3 how much of the work need not happen; Q4 whether statements, file layout and upkeep fit the workload; Q5 whether
any part should be replaced today; Q6 where each part's tipping point is; Q7 how this compares with industry practice and
whether today's alarms would catch a failure; Q8 what should have been asked and was not.

Deliverables, both under the repository-root `audits/` directory:
- `audits/telemetry-read-write-<sha>.yaml` -- the audit record (Section 14).
- `audits/telemetry-read-write-<sha>.md` -- a prose report, at most 1500 words (Section 14).

Write boundary: the ONLY files you create or modify in the repository tree are those two deliverables. Regenerating
gitignored local caches per Section 5 is expected and does not breach the boundary (never commit them). Scratch files
outside the repository tree are allowed. You draft; the human disposes.

## 2. CANDIDATE OBSERVATIONS vs VERDICTS -- THE EPISTEMIC CONTRACT

This prompt hands you FACTS (Section 10) and CANDIDATE hypotheses (below). It hands you no verdicts. ASSUME NO CANDIDATE
IS A REAL DEFECT UNTIL YOU TRACE IT. A run that merely confirms the candidates below has failed. A candidate may be a
deliberate trade-off, already owned, false, or true and unimportant. C17, C18 and C19 state the opposite reading on
purpose; weigh them as seriously as the rest.

Two different things are recorded, and they are not the same:
- A FINDING is a defect: a read, a write or a piece of upkeep that fails or gives a wrong answer, today or on a course to;
  a failure that nobody is told of or that the records cannot explain; or a setting or dependency that will cause one.
  Findings carry severity.
  File one finding for each root cause, that is, for each thing that has to be fixed: a job that fails and an alarm that
  stays silent about it are two.
- An OPPORTUNITY is a change that would improve an objective O1-O5. It lives in `optimisation_inventory` and carries
  saving, effort, cost and risk, never severity. It may point at a finding or stand alone.
The dividing line: work that succeeds but is slower, larger, repeated or dearer than it need be is an OPPORTUNITY, not a
finding, unless it causes a failure named above.

Adjudicate every candidate C1-C19 in `candidate_adjudication`, one row each, with one outcome:
- `finding`: it holds and is a defect. Name the finding id(s). The finding's `roadmap_crossref.classification` is `novel`
  (no roadmap item, Decision or open rec owns it), `planned-insufficient` (an owner exists, and in your judgment its
  stated acceptance would not remove the defect) or `planned-unbuilt` (an owner with an adequate remedy exists, and the
  remedy is neither built nor in progress).
- `opportunity`: it holds, is not a defect, and a change would still be worthwhile. Name the inventory id(s).
- `holds-no-action`: it holds and nothing should change. Add a `rejected_candidates` row naming the trade-off or the
  compensating control.
- `false`: the evidence refutes it. Add a `rejected_candidates` row naming that evidence.
- `covered`: it holds and is a defect, and an owner with an adequate remedy has it built or in progress. Add a
  `rejected_candidates` row naming the owner.
- `undetermined`: the evidence cannot settle it. Say what measurement would.

"In progress" is pinned: a roadmap item whose status is `in_progress` or `complete`, or a rec whose id is listed under
`bundled_recommendations:` in a file under `docs/plans/`. Anything else is not in progress.

For C17 to C19, `holds-no-action` means that the opposite reading is right. A compound candidate may be split: give the
outcome that fits its main claim and describe the rest in `note`. Findings and opportunities that come from no candidate
are expected. E-numbers refer to Section 10.

- C1. A write passes one bound parameter per cell, and that shape, not the data, sets the write's cost (E12, E13).
- C2. The production write transaction lengthens with the number of rows in the request (E7).
- C3. The capture client asks the writer for its capabilities on every pass that has rows; those calls are 42 percent of
  all writer calls (E6).
- C4. The structured reader's engine limit (300 MB, one thread) and its function's memory (1,024 MB, peak 617 MB) were
  set separately (A3, A4, E3).
- C5. A worker that has run out of memory can keep failing on later reads (E4, A5).
- C6. Every structured read but two re-derives state and removes duplicates from raw events; nothing is precomputed (A6).
- C7. An answer is built in full, encoded twice, and only then compared with the 6 MB limit (A2).
- C8. The transcript reader masks at 4-6 MB a second and masks a row's whole payload again for each page of it (A8, E16).
- C9. Bulk readers issue one call per row, session or day, one after another (A11, E10).
- C10. One CI check uses 36 percent of all structured-reader time, and scheduled checks and CI together make about 70
  percent of its calls (E5).
- C11. Capture parses the whole transcript again on every pass (A1, E17, E18).
- C12. The number of data files left after a merge pass has grown from 26 to 329 in eight weeks (E9).
- C13. The weekly storage cleanup has not finished since 2026-11-29, and no alarm is defined on its finishing (E9, A10).
- C14. The writer is sized at 3,008 MB and has not used more than 481 MB (E6).
- C15. The pinned engine version leaves support in March 2027, and its successor behaves differently on the reads that
  fail today (E14, E19).
- C16. The same work runs two to three times faster in a compiled language in the two places it was tried (E16, E17).
- C17. (Opposite reading.) Volume and cost are small enough that most of this is not worth changing (E8, E11).
- C18. (Opposite reading.) Python is a negligible part of a structured read, so its language is not a lever (E15).
- C19. (Opposite reading.) Write time has been stable for two months, so nothing is getting worse (E7, E8).

## 3. READ FIRST -- DISAMBIGUATION TRAPS

- "Reader" names three functions. The STRUCTURED reader (`agent-platform-ducklake-telemetry-reader`) and the TRANSCRIPT
  reader (`agent-platform-ducklake-telemetry-content`) are in scope. The ops reader (`agent-platform-ducklake-reader`)
  serves recommendations and decisions and is in scope only as blast radius (Section 4).
- "Writer" likewise: the telemetry writer is in scope, the ops writer only as blast radius.
- "Memory limit" names two limits: DuckDB's own `memory_limit` (300 MB, set in SQL on both telemetry readers) and the
  Lambda function's memory size. An `OutOfMemoryException` comes from the first, `Runtime.OutOfMemory` from the second.
- "Cold" means one of two things: a new execution environment (connect p50 11.5 s), or the first time an open connection
  touches a table's files. Say which.
- On Lambda, memory size also buys CPU: 1,769 MB is one full vCPU. An unused megabyte is not automatically waste.
- `commit_ms` in the writer's log is the whole transaction body (the MERGE and the COMMIT, and any retry), not the COMMIT
  alone (A7).
- "Masking" runs in three places with two profiles: at capture (`write_time`), again in the writer as a tripwire on staged
  transcripts (`write_time`), and in the transcript reader (`read_masked`). Speeds in E16 are for `read_masked`.
- [lab] figures come from made-up data on a local disk with four x86 cores. They support ratios and shapes, never
  production times, and their memory figures leave out what the engine keeps of files it downloads (E9b). [live] figures are
  production, one week, with one incident day in it (2026-12-22).
- The E-rows measured the code on main at commit b15eff2b (2026-12-22); the A-rows were read at commit d41ec998. You judge
  the audited tree. `git log --oneline b15eff2b..origin/main -- src scripts terraform config` lists what has merged since; the
  transcript search in A8 is one such change. Where a merged change altered what an E-row measured, keep the E-row as the
  "before", say what merged, and mark what rests on it HYPOTHESIS. IF git does not know the commit, run
  `git fetch --unshallow origin` once; IF that fails too, say so in `meta.contract_notes` and judge the tree as you find it. An
  anchor whose content moved within its file still resolves; record it as stale only if the content is gone or changed.
- The window verbs' own latency is unknown per verb in production, because the log line carries no verb (E5).
- An audit of 2026-07 advised staying on Python (`audits/rust-lambda-executor-feasibility-842ff92.yaml`). Its main subject
  was the agent executor and durable personas; it also rated the DuckLake functions of that time "Keep Python", before the
  telemetry functions existed. It is a prior view, not precedent.
- An audit of 2026-11-15 (`audits/ducklake-api-latency-442ff085.yaml`) kept the engine provisionally (confidence
  HYPOTHESIS) with a written condition for looking again. See E20.
- The catalog runs on Neon today and is now awake nearly all day (the operator, 2026-12-22), so it no longer costs less for
  being idle. Decision 253 moves it to RDS PostgreSQL; that is decided, owned (rec-4223) and not built. Take an always-on Neon
  as today's baseline and RDS as the known future: every finding and inventory row says in `after_rds_move` whether it still
  holds then.
- `packages/ontheloop-rs/` is a reserved package name with none of this system's code. The repository has no Rust build.
- "Tier" names roadmap items (`T2.52`) and test tiers. Neither is a maturity level (Section 15).

## 4. SCOPE

Surfaces, each rated separately:
- S1 Capture [built]: `src/turn_capture/`, `scripts/telemetry_capture/`, `src/sensitive_values/`, and the verdict-persona
  send (`scripts/personas/telemetry_send.py`, `scripts/personas/transcript_ingest.py`). Its time, memory, call pattern
  and parsing code; not which facts it captures.
- S2 Write path [built]: `src/lambdas/ducklake_telemetry_writer/`, `src/telemetry/`, `src/row_rules/`,
  `src/common/ducklake_telemetry_*.py`.
- S3 Structured reader [built]: `src/lambdas/ducklake_telemetry_reader/`, `src/common/ducklake_event_read*.py`,
  `src/common/ducklake_read_deadline.py`. The registry holds 19 verbs; this function serves 18 of them.
- S4 Transcript reader [built; searching several days at once is designed-unbuilt]:
  `src/lambdas/ducklake_telemetry_content_reader/`, `src/common/ducklake_content_read_verbs.py`,
  `src/common/ducklake_event_content.py`.
- S5 Storage and upkeep [built; the RDS move is designed-unbuilt]: partitioning, merging, the weekly cleanup and the
  catalog: `src/common/ducklake_maintenance*.py`, `src/common/ducklake_gc_*.py`, `src/lambdas/ducklake_maintenance/`,
  `terraform/personal/ducklake_maintenance_telemetry.tf`.
- S6 Demand [built]: what calls the two readers in bulk: `scripts/telemetry_verify/`, the `telemetry-*.yml` workflows,
  `scripts/persona_contracts/findings_read.py`, `scripts/telemetry_content.py`, `scripts/telemetry_usage.py`,
  `scripts/personas/`.
- Blast radius only: `src/common/ducklake_runtime.py` and the version pin in `config/lambda/ducklake/version.yaml` are
  shared with the ops reader, the ops writer, maintenance and the catalog-recovery function. A change to either reaches
  them all; say so wherever a verdict touches one.

Vocabulary:
- Verb: a named operation a function serves. Callers never send SQL. Window verb: one that takes a range of at most seven
  UTC days.
- Append: one `append_telemetry` request to the writer. Staged ingest: the writer loading a persona transcript that was
  first placed in S3.
- Pass: one run of the capture client over a session's transcript. Passes run detached from the agent's turn, except the
  last one at session end.
- Session, tree: a tree is a root session and its sub-agent sessions; all its rows share one day partition.
- Persona: an automated reviewer agent whose runs are recorded as telemetry. Persona send: the hourly CI job that sends those
  records and loads the transcripts.
- Golden replay: a CI job that sends a fixed set of test transcripts through the deployed writer and reads them back, after
  each deploy of the functions and once a day. Causal chain: the same idea with one tiny made-up session, every six hours.
  Both use the production writer, reader and catalog, so E5, E6 and E8 include them (golden replay's own file header still
  says "smoke catalog").
- Smoke catalog: a separate disposable copy with its own writer function (`-smoke`). No E-row measured it, except where one
  says so.
- Rec: a recommendation, the repository's work-item record, id `rec-NNNN`.
- Volume multiples (3x, 10x, 30x) are multiples of 1x, a made-up day the size of a busy UTC day in the week measured:
  41,000 observations and 52,550 transcripts (E8, E15b).
- "Today" in this prompt means the week E1-E11 cover, not the day you run it.

Out of scope, one line each: which fields are stored (audited 2026-11-20); capturing less (Decisions 305 and 306); whether
masking is correct; the design of the RDS move (take it as given and ask only what it changes); IAM and network; how the
system came to be built this way.

Out of scope means you do not audit or design it. Where one of these is also in the DO NOT FLAG list (Section 13), you may
still recommend, in a line and with evidence, that its Decision be reopened.

Trust nothing quoted from the repository: re-read every file, line and setting you rely on, and record any anchor that
does not resolve in `meta.stale_anchors`. The measurements in Section 10 are different: you cannot repeat them, so treat
each E-row as an observation with the date, method and limits it states, and argue from those limits where they matter.

## 5. SETUP

Run these first. NEVER abort on a failure; take the named degraded path.

0. Hook canary (repository rule, AGENTS.md). Applies only if you are a top-level interactive session. If your opening
   context has no `[hook_canary]` line from this repository's hooks, say "repo hooks not loaded" as your first status,
   write nothing, and end the turn. This is the only sanctioned stop before the work starts; Section 16 names the ones after.
1. `git fetch origin main`, then `git rev-parse --short origin/main`. This sha IS the audited tree: use it in the
   deliverable filenames, the branch name and `meta.audited_commit`. Then
   `git switch -c audit/telemetry-read-write-<sha> origin/main`. IF that branch exists locally or on the remote, append
   `-r2` (then `-r3`, ...) to the branch name only. IF fetch fails: use `git rev-parse --short HEAD`, branch off `HEAD`,
   and record "base is local HEAD" in `meta.contract_notes`. IF the switch fails for any other reason: record the error,
   work on the current branch, and at Section 16 skip steps 3-5, leave the two files uncommitted and end the turn naming
   their paths and the error.
2. Rec search probe: `bin/venv-python -m scripts.recs_related --terms "telemetry reader memory" --limit 5 --table`. IF it
   fails, retry once. IF it fails again: do NOT abort. Set `meta.degraded_dedup = true`, set `confidence: HYPOTHESIS` on
   every finding whose `roadmap_crossref` rests on a rec search, with `dedup_hit_count: null`, dedup against the roadmap
   and `docs/DECISIONS.md` only, use the rec descriptions in Section 13 as the only rec content, and proceed.
3. External lookups: at most 12 web searches and page fetches in total -- do NOT exceed -- and only to confirm a current
   external fact a verdict depends on (engine releases, Lambda features, library support, prices). Record each URL where
   you use it. IF web access is unavailable: set `meta.web_unavailable = true`, rely on E19, and mark anything that needed
   more `confidence: HYPOTHESIS`.

You measure nothing. Do not call the telemetry writer or either telemetry reader, do not query CloudWatch, and do not run
a benchmark, local or live. Where the evidence cannot settle a point, name the cheapest measurement that would. Two
reasons: the structured reader has a known failure that one large read can set off for other callers (E4), and this audit
is for judgment. Running small read-only commands over repository files (counting lines, parsing YAML) is fine.

## 6. NORTH STAR

The bar you judge each surface against. These are judgment bars, not absolutes: argue each case.

- NS1 Nothing is lost and nothing fails quietly. A read or write that cannot finish says so in a typed way, the next one
  is unaffected, and an owner hears about it without looking.
- NS2 Memory is bounded by design. What a request may hold is known before it runs, does not depend on how much data
  arrived that day, and the limits at each layer fit together.
- NS3 Work is in proportion to need. Reading new facts should cost in proportion to what is new; asking the same question
  twice should not cost twice for no reason.
- NS4 The mechanism fits the workload. The cheapest mechanism that serves the access pattern is the right one, and it is
  the smallest change that reaches the goal, not the most thorough one.
- NS5 Headroom is known. For each part someone can say what breaks first as volume grows, at what volume, and what would
  warn them. (The repository's own bar: a component kept in place past a measured trigger is a failure signal,
  `docs/contracts/north-star.yaml` NS.3.)
- NS6 A change to one part stays in that part. It can be tested without production, reverted alone, and does not split
  code that several functions share.

## 7. THE QUESTIONS

Answer Q1 to Q4 before Q5 and Q6. Each question has its own entry in `question_answers`; the tables named here are defined in
Section 14.

Q1. Where do time, memory and bytes go on each path? Fill `attribution`: for each of S1 to S5, the layers that hold the time
and the layer that sets peak memory. Layers:
- `python`: the client's or function's own code, outside the engine;
- `parameter_binding`: turning values into statement parameters and resolving the placeholders and casts they bring;
- `statement_planning`: the rest of parsing and planning a statement;
- `statement_execution`: running it, storage waits included where nothing measures them apart;
- `object_storage`: S3 time, only where a row measures it apart;
- `catalog`: catalog queries and the COMMIT; `serialisation`: encoding and decoding requests and answers;
- `connect`: opening a connection, extension loading and attaching included;
- `unknown`.

The pieces of the MERGE in E12 were timed separately and overlap: scale them in proportion so that they add up to the whole.
Shares are of the time inside the function, or inside the client process for S1; what a caller waits on top of that (E5's
hand-timed calls against E15) goes in `prose`. Take shares from Section 10 with the arithmetic shown; where a share cannot be
derived, use `unknown` and name the measurement. Give at most four layer rows for each of these situations, and add none: S1
the final pass on a 4.5 MB transcript; S2 a 200-row append on an open connection, and an append on a new one; S3 a one-day
`sessions_window` on an open connection, and on a new one; S4 one page of a 1 MB row; S5 one merge pass, and the weekly
cleanup. A layer you name from [lab] rows counts as named, marked HYPOTHESIS. In `prose`, also say what the functions,
monitoring, the catalog and CI each cost to run today (E11).

Verdict: `attributed` if in every one of these situations you can name the layers that hold at least three quarters of the
time and the layer that sets peak memory; `unattributed` if you can on none; otherwise `partially_attributed`.

Q2. What causes each failure, and do the limits fit together? Fill `failures`, one row for each of:
- M1 the persona listing running out of memory over more than one day;
- M2 a worker that keeps failing after one such failure;
- M3 answers over the 6 MB limit;
- M4 the weekly cleanup running out of memory or time;
- M5 capture memory growing with the transcript;
- M6 the limits as a set: engine limit, spill limit, function memory, answer cap and time limit across the three functions
  and maintenance. For M6 the row asks whether they are coherent: `no_failure` if so, `configuration` if not;
- M7 failures that are not about memory: calls refused because too few copies may run at once (E1, E10b), calls that ran out
  of time, arrival runs that failed (E10), and a last capture pass cut off by its deadline, by a failing writer or by the
  container ending (A11): what is lost, and who is told.

Row and question verdicts share one enum: `configuration` (a limit is set wrong for sound work), `query_shape` (the statement
or the answer holds more than the question needs), `engine_limit` (the engine cannot do sound work within a sound limit),
`error_handling` (what happens after a failure, not the failure itself), `capacity` (too little may run at once), `mixed`,
`undetermined`. M5, M6 and M7 may also be `no_failure`. The question's verdict is the cause M1 to M4 share, or `mixed` when
they do not share one.

Q3. How much of the work need not happen at all? Fill `demand`, one row for each of:
- D1 the arrival check; D2 the daily verification monitor; D3 golden replay and the causal-chain check;
- D4 the capability handshake; D5 one-call-per-item bulk reads;
- D6 masking the same text more than once (at capture, as a tripwire, and per page);
- D7 re-reading the transcript on each pass; D8 recomputing state and duplicates on each read (A6).

Give each row's weekly cost and avoidable part in busy seconds a week, stated separately for functions, CI jobs and capture
processes. Rows overlap (D8 is inside D1, D2 and D3), so never add them up.

Row and question verdicts share one enum: `necessary` (less than a tenth of the row's seconds is avoidable),
`reducible_within_contracts` (no Decision changes), `reducible_only_by_reopening_a_constraint` (name the Decision),
`undetermined`. "The row's seconds" are all three kinds together. Where only part of what is avoidable needs a Decision
reopened, the larger part sets the row's verdict and `constraint` describes the other. The question's verdict is the verdict
of the ONE row among D1 to D7 with the most avoidable function and CI seconds together; name that row. D8 is left out of this
choice because its seconds are inside the others. It is `undetermined` if you could not judge most rows. Capture seconds are
reported and not counted here.

Q4. Do the statements, file layout and upkeep fit this workload, and what breaks first at ten times the rows? Fill
`design_fit`, one row for each of:
- F1 the MERGE's form; F2 one commit and one set of files per request;
- F3 the day partition with no declared sort order; F4 the merge trigger and its result;
- F5 the weekly cleanup's closing check;
- F6 the readers' query form (duplicate removal, conflict comparison and list-building, A6);
- F7 the connection settings (`threads=1`, the 300 MB limit, inlining off).

Row and question verdicts share one enum: `fits` (needs no change); `avoidable_by_tuning` (a setting or a statement changes,
while the stored layout, the commit pattern and what callers are promised stay as they are; a number recorded in a file under
`docs/contracts/` is a setting, not a promise); `needs_redesign` (one of those three changes); `inherent` (a cost this
workload has to pay); `undetermined`. Give each row the ONE objective it serves most. In `prose`, give the order in which
parts break as volume grows through 3x, 10x and 30x, with the limit each one hits, and say separately what breaks through
elapsed time alone while the daily volume stays as it is (E8b). A15 lists the thresholds the repository has already written
down for the write shape: start from those, and say so if you would change one.

The question's verdict is the most far-reaching row verdict in this order: `needs_redesign`, `avoidable_by_tuning`,
`inherent`, `fits`; name the rows that set it. It is `undetermined` if you could not judge most rows.

Q5. Should any part be replaced TODAY? Q5 answers for today's volume; Q6 says at what volume the answer changes. Work the two
together, part by part, and judge each part ON WHAT IS LEFT AFTER THE FIXES YOU RECOMMEND IN Q1-Q4, never on today's figure
alone. The ASSUMED FIXES for a part, in Q5 and Q6 alike, are the inventory rows that touch it with `recommended: yes`, effort
XS, S or M and `reopens_decision: null`, leaving out any row that is itself the alternative being judged. Give each rec in
Section 13 that serves one of O1 to O5, whose remedy you judge adequate, and which is in progress or was merged after the
week measured, an inventory row with `recommended: "yes"`, so that it is assumed too. If you recommend moving to a newer
engine version, that move is an assumed fix for every other part. List them in `fixes_assumed` and `cheaper_fixes_assumed`.
Fill `replacement`, exactly one row for each of these eight parts, against the alternative named here:
- four language rows, one for each place Python does work on these paths. The alternative of each is rung 3 or rung 4 of the
  ladder below, whichever has the lower `tipping_multiple` in Q6, or rung 3 if neither has one; name it:
  - `language_masking`: pattern matching over text, wherever `src/sensitive_values/` runs;
  - `language_transcript_parsing`: capture, from reading the transcript to finished rows, client start-up included;
  - `language_row_checking`: the writer's checks before the transaction, and turning values into statement parameters;
  - `language_request_handling`: everything else the own code of the writer and the two readers does: decoding requests,
    turning results into rows, encoding answers. Maintenance, the consumers (A13) and capture's sending code are in no
    language row;
- `engine_version`: the pinned DuckDB and DuckLake versions, whose support ends on a known date (E19). Alternative: DuckDB
  2.0.x with DuckLake 1.1. Say when, and with what tests;
- `engine`: DuckDB as the query engine. Alternative: one other engine that reads Parquet; you choose it, name it and say why
  it is the strongest competitor;
- `table_format_and_store`: DuckLake over Parquet in S3. Alternative: the rows themselves in the PostgreSQL instance the
  catalog is moving to. Decision 84 says DuckLake is the sole backend; you MAY recommend reopening it, by name and with
  evidence. Do not avoid the option because a Decision stands in its way;
- `compute`: Lambda functions, opening a connection in a new environment included (E2, E6, E20). Alternative: one
  long-running service running the same code. Memory size and processor type (x86 or arm64) are inventory rows, not this one.

Row verdicts: `keep` (no change); `keep_and_tune` (stays, with changes from your inventory); `upgrade` (a newer version of
the same thing); `replace_component` (a bounded piece is swapped behind the same interface; for a language row, rung 3 or 4);
`replace` (the whole part becomes something else; for a language row, only where `language_everything` in Q6 has a ground);
`undetermined_needs_experiment` (no range can be defended).

GROUNDS. `replace_component` and `replace` need one of three grounds, named in the row: the part's `tipping_multiple` in Q6
is 1 or less; its `time_payback_multiple` is 1 or less and you argue that the waiting is worth the cost; or a trigger that is
not about volume has already happened. Without one the verdict is `keep` or `keep_and_tune`, however near the tipping point
is: Q6 carries that news. An `upgrade` needs none of these; say what it brings.

The question's `verdict` is the most far-reaching row verdict in this order: `replace`, `replace_component`, `upgrade`,
`undetermined_needs_experiment`, `keep_and_tune`, `keep`. Its `language_verdict` is the most far-reaching among the four
language rows only; open `prose` with it.

For each row state: the part's share of time or memory now and what remains after your fixes; the most replacing it could
gain (never more than what remains); what the part costs to run now, and the most that replacing it could save out of what is
left after your fixes, in USD a month (for rung 4, both are out of what is left of the whole program; E11: take the language,
engine and compute rows from the functions' cost, and `table_format_and_store` from S3 storage, maintenance and the writer's
statement time. The PostgreSQL instance is paid for either way and is not a saving; a larger one, if the rows need it, is a
new running cost. Rows share the same dollars, so never add them up); the cost to move, in the unit pinned in Section 14;
what would be lost; and the cheapest experiment that would settle it, with the result that would change your verdict.

Ladder for the four language rows: (1) a better algorithm; (2) push the work into the engine; (3) a native module for one hot
loop, called from Python; (4) rewrite one function, or the capture client, as one program: the one where most of the row's
time is spent, named in the row, with all its lines counted as replaced and the saving on all of its own code credited,
whichever language row that code belongs to; (5) rewrite everything. Rungs 1 and 2 are fixes, and belong in the inventory.
Stop at the lowest rung that leaves no ground for a higher one, and say why each lower rung falls short.

Q6. Where is the tipping point for each part, and when would a rewrite in Rust be justified? The operator asked this in those
words: not only "does it survive ten times today's rows", but what the tipping point actually is. Fill `tipping_points`,
exactly one row for each of the eight parts of Q5, against the same alternative, plus:
- `precomputed_results`: storing derived results instead of deriving them on every read;
- `language_everything`: one compiled language for the structured reader, the transcript reader, the writer and capture (in
  A13: the first four groups, which hold masking and `gate.py`; `src/row_rules/`, 435 lines; and the shared runtime; not
  maintenance or the consumers).

State everything as a MULTIPLE OF TODAY. A multiple m means the measured week with m times the agent work: m times as many
writes, each of today's size; m times as many reads, each over days that hold m times the rows (E15b shows how a read's time
grows with that); and a busiest day of m times 1x. Dollars follow seconds. Which verbs make up the reads is unknown (E5):
where it matters, let `sessions_window` stand for them all in seconds and dollars; for a limit take whichever verb in E15b
reaches it first once the assumed fixes are in place. One row differs: `language_transcript_parsing` is driven by transcript
size, as a multiple of the one 4.5 MB transcript measured (E17, E18), and is HYPOTHESIS because the usual size is unknown. If
another measure (total rows stored, days in a window, readers at once) would reach a limit first in some row, name it and its
value in `other_driver`.

For each row, for the part as it would be with the assumed fixes of Q5 in place:
- `limit_multiple`: where a hard limit is hit that the alternative would relieve (name it: engine memory, function memory,
  run time, answer size, concurrency; for capture, the memory of the agent's own container, 16 GB with four cores where this
  was measured, of which you judge how much a capture pass may take, and the 30 s after which the last pass hands over to a
  detached one, A11). `none` where it relieves none. A limit that is only a setting is taken at the highest value you judge
  sound to set it to; give that value, and where it is a function's memory, use its higher price in the cost test.
- THE COST TEST, the main one. `saving_today_usd_month`: what the alternative would save in running cost at today's volume,
  less any new running cost it brings; zero or below is allowed. Running cost is what E11 lists; an item E11 calls not
  measured may enter as a stated range, marked HYPOTHESIS, except model usage, which goes in `prose` only (below).
  `saving_needed_usd_month`: the one-off cost plus one year of added upkeep, both priced with E11b, divided by 12. One year
  is a yardstick: where three years (the one-off cost plus three years of upkeep, divided by 36) would change the band, say
  so in `arithmetic`. `cost_payback_multiple`: the second divided by the first where the saving grows in proportion to
  volume; otherwise solve for it and show how; `none` where no volume gets there. Each language row carries the whole cost of
  a first compiled build, as if it were the only one done; `language_everything` carries it once.
- `time_payback_multiple`, THE SECOND TEST: where the alternative would save ONE HOUR A WEEK of waiting. Waiting is time an
  agent session, a merge, a deploy or a person is held up; A11 says who waits for what. Take all 7,964 s of E5's second group
  and all 2,570 s of E10b as waited for, which is the generous case; capture, the writes it makes and jobs nobody waits for
  count as zero here; their seconds belong in Q3. The hour is a yardstick to make rows comparable, not a policy.
- `tipping_multiple`: the lower of `limit_multiple` and `cost_payback_multiple`; `none` if both are `none`. Any of these may
  be a range: then the lower end decides, and you say so. Estimate before you give up: a range marked HYPOTHESIS is better
  than `undetermined`, which is for a row where no range can be defended.
- `band`: `already_passed` (1 or less), `within_10x`, `beyond_10x`, `not_volume_driven` (`tipping_multiple` is `none`: only a
  trigger other than volume would justify it), `undetermined` (name the measurement that would settle it).
- `time_comes_first`: "yes" where `time_payback_multiple` is a number and `tipping_multiple` is higher or `none`; say in
  `prose` what that would mean for the operator. It does not move the band.
- `when_at_present_growth`: months until `tipping_multiple` if the rise in E8b goes on, written as "N months at E8b's rise,
  never at a flat volume". Use the rise in commits, 1.36 times every four weeks; for a row driven by reads, give as well what
  the rises in reader calls (3.05) and busy seconds (0.96, so never) would make of it. Fill it for the band `within_10x`
  only, and `null` elsewhere: E8b's swings are too large to carry further. `null` for `language_transcript_parsing` too.
- Show the arithmetic with E-numbers so a reader can redo it. List triggers that are not about volume, for example giving
  adopters one program to install, support for a version ending, or a second team needing the same component, and what each
  would change. Say what to watch: the signal, where it is recorded today or that it is not, and the level at which to act.

Two things the numbers leave out, to be answered in `prose`:
- The making may be treated as free. The work is done from a flat-rate allowance, so the operator may set
  `saving_needed_usd_month` aside. Any saving then pays at once, which is why there is no band for this case: list the rows
  whose `saving_today_usd_month` you would still call worth having, and say why.
- E11 leaves out what a slow, failed or oversized answer costs an agent in model usage. For each row where you find it
  plausible that counting this would tip it, say how many USD of model usage a month it would have to save.

The question's verdict is the band of the row with the lowest `tipping_multiple` among the rows driven by daily volume; if
none has one, whichever of `not_volume_driven` and `undetermined` holds for more rows (`undetermined` on a tie), and
`nearest_tipping_point` is `null`. Open `prose` with a direct answer, in plain words, to "when would a Rust rewrite be
justified?", for a single component and for everything: on cost first, then on waiting time, and with what it would save a
month today beside what making it would cost. For both, say at what price of making the band would change with upkeep as in
E11b, and at what upkeep with the price of making as in E11b, or that none would change it, so that the operator sees how
much of the answer rests on E11b's yardstick.

Q7. How does this compare with industry practice, and would today's alarms catch a memory or upkeep failure? Rate every row
of this EXTERNAL CHECKLIST in `external_checklist`: `met` (every clause holds), `missed` (none holds), `partial` (some hold,
or none holds and you argue a property-matched compensating control). The surfaces in brackets are the ones the row counts
against in Section 15. Rate a row on the worst of those surfaces, and list in `missed_on` the ones where no clause holds and
you argue no property-matched control. Most rows were written with this system's known behaviour in view. Where you judge
that a row is not established practice, set `counts: no` and say why; it then counts for nothing in the verdict or in Section
15.
- EC1 Small writes are batched, buffered or inlined so that file and commit counts follow volume, not request count. [S2, S5]
- EC2 Bulk rows reach the engine as one columnar, array or document parameter, not one literal or placeholder per cell. [S2]
- EC3 The engine's memory limit is derived from the process's memory, spills within a known bound, and a process that has run
  out of memory is replaced or reset before it serves again. [S3, S4, S5]
- EC4 Answers are paged or streamed to a bounded size, and size is known before the whole answer is built. [S3, S4]
- EC5 Repeated questions over closed periods are answered from stored results, or a stated reason says why not. [S3, S6]
- EC6 Pollers and monitors read only what changed since they last looked. [S6]
- EC7 Compaction and expiry run to completion on a schedule, hold file counts to a bound, and their failure is visible. [S5]
- EC8 Alarms fire on what callers experience, on every route they use, and a scheduled job is watched for completion, not
  only for starting. [S2, S3, S4, S5]
- EC9 Every call records its operation, caller, rows, bytes, duration and peak memory. [S2, S3, S4]
- EC10 Capacity is tested at a stated multiple of present volume, and the test runs when the path changes. [S2, S3, S5]
- EC11 Native engines and drivers are kept on supported versions, and an upgrade is rehearsed against a copy of the data.
  [S5]
- EC12 A change of language or engine is decided on a profile of the running system, with the gain bounded by the measured
  share. [S1, S2, S3, S4]

Then answer the second half: for M1 to M4, would the alarms in A10 have told an owner, and after how long? Verdict, over the
rows that count: `sufficient` if none is `missed` and an owner would have heard of each of M1 to M4 within a day;
`insufficient` if half or more are `missed`, or an owner would have heard of at most one of the four; else `partial`. In
`prose`, say how many of the `missed` rows only restate a candidate from Section 2.

Q8. What should have been asked and was not? Answer these seeds, then add your own:
- What does the RDS move change in each measured phase, and does it move any tipping point? E20 holds an earlier answer,
  given for the ops functions; test it for telemetry.
- Appends that opened a new connection took 46 percent of all append time in the week, counting their whole duration (E6). Q5
  counts that under `compute`. Is that the right place, and what is the least change that would remove it?
- Would adopting an existing trace store, hosted or self-run, now beat keeping this home-built one? Say what would have to be
  true, and name the Decisions it would reopen (84, 199 and 239 at least).
- Which single measurement, if it were recorded from tomorrow, would settle the most open rows in Q5 and Q6?
- If only one week of work were spent on all of this, what should it be spent on?
- What in this evidence is most likely to mislead a reader?
- What does the present system spend on watching itself (E11), and is that in proportion?
- Nothing ever leaves these tables (E8b). Should old days be archived, moved to a cheaper form or dropped at some age, what
  would that relieve, and which Decision would it reopen?

## 8. RUBRIC

Rate each surface S1-S6, as it stands before any fix, on each dimension: `strong` (the property holds on every path of the
surface you looked at), `adequate` (most of it holds, and the gap causes no defect), `weak` (less than most of it holds,
or a gap causes a defect: a finding, or a candidate you marked `covered`), `absent` (nothing of it holds, whether or not
that causes a defect) or `n/a`. `n/a` is correct and costless where a dimension does not structurally apply; never
manufacture a rating or a finding to fill a cell.

- VD1 Measurable: time, memory and work can be attributed to an operation from what is recorded. (NS1, NS5; Q1)
- VD2 Memory bounded and recovers: a request's memory is bounded by design and one failure does not cause the next.
  (NS1, NS2; Q2)
- VD3 Work in proportion to need: no material repeated, redundant or discarded work. (NS3; Q3)
- VD4 Statements and layout fit the workload. (NS4; Q4, Q5)
- VD5 Headroom: what breaks first, and when, is known and comfortably away. (NS5; Q4, Q6)
- VD6 Failures are seen: an owner learns of a failure on every route and every scheduled job. (NS1; Q7)
- VD7 Cheap and safe to change: tested without production, reverted alone, small blast radius. (NS6; Q5)

## 9. DEEP-DIVES

Put each answer in the `prose` of the first question it names.

- DD-A One append, end to end (Q1, Q4, Q5). Follow a 200-row append from the capture client to the committed file: how
  many round trips, how many times each row is checked, copied or re-encoded, and what the statement's form costs at each
  row count in E7 and E12. State what remains of the write's time if the form changed and nothing else did.
- DD-B One persona listing, end to end (Q2, Q5). Read PERSONA_RUNS_SQL and say which intermediate results are held at
  once, which of them the caller uses, and whether the failure would survive (i) a smaller answer, (ii) a larger limit,
  (iii) the newer engine. Use E13b, E14 and E15b.
- DD-C One cleanup, end to end (Q2, Q4, Q7). Read `gc_ops` in `src/common/ducklake_gc_ops.py` (from line 100) in order and
  say what has already happened to storage when the closing check fails, what the failure therefore costs, and which alarm
  in A10 is tied to a step before it and which to a step after.
- DD-D One question asked every day (Q3, Q6). Take the arrival check and the daily monitor. Say what each re-reads that
  could not have changed since the last run, and what the least work would be that still proves the same thing.

## 10. GROUNDING MAP

This map spends your cognition on judgment, not on searching. Verify an anchor before relying on it. Facts here are stated
without a verdict; if a phrase reads as one, ignore the tone and use the fact.

### Code and configuration (A-rows; re-read before use)

- A1 Capture. `src/turn_capture/transcript.py:124-135` splits the whole file and `json.loads` every line;
  `src/turn_capture/record_turn.py:110-119` parses the tree once per distinct set of limits, so a pass may parse more
  than once; `record_turn` is at line 203. `scripts/telemetry_capture/runner.py:99-120` sends `describe` and checks the
  writer's caps; line 325 calls it on every pass that has rows. Caps: 2,000 rows a table, 5,000 a request, 5,242,880
  bytes (`scripts/telemetry_capture/transport.py:38-40`).
- A2 Structured reader. `src/common/ducklake_event_reads.py:387-389` runs one statement and builds a list of dicts from
  `fetchall()`. `src/lambdas/ducklake_telemetry_reader/handler.py:96` copies the rows, line 126 encodes the body, and lines
  129-145 encode the whole response again to measure it and answer 413 above 6,000,000 bytes (line 24).
- A3 Engine limits on both telemetry readers: 300 MB of memory, spill to `/tmp` capped at 300 MB
  (`src/common/ducklake_event_reads.py:32-34`, applied at 411-413). The writer and maintenance set neither a
  `memory_limit` nor a `temp_directory`; the engine's defaults are 80 percent of the memory it detects and `.tmp` under
  the working directory, which is read-only on Lambda. `SET threads=1` for every function
  (`src/common/ducklake_runtime.py:293-296`, with its reason). Eight threads were tried for telemetry reads on
  2026-10-19, when the ops reader still served them, and withdrawn, because one verb then missed its 100 s deadline
  (`docs/contracts/ducklake_telemetry_reader.yaml:88`). Inlining is off for every table (`ducklake_runtime.py:286-288`
  and 320), so each write makes Parquet files at once.
- A4 Functions (Terraform): structured reader 1,024 MB, 120 s, reserved concurrency 4
  (`terraform/personal/ducklake_telemetry_reader.tf:76-83`); writer 3,008 MB, 120 s, 5
  (`ducklake_telemetry_writer.tf:128-134`); transcript reader 1,024 MB, 120 s, 1
  (`terraform/bootstrap/telemetry_content_reader.tf:132-137`); maintenance 1,536 MB, 900 s, singleton
  (`terraform/personal/ducklake_maintenance.tf:181-197`, where lines 182-191 give the reason for its size). All Python
  3.12 on x86_64. The API route's timeout is 120 s (`terraform/bootstrap/agent_ducklake_api.tf:26`). Reserved concurrency
  is set against the catalog: twice the reserved figure must stay within each login's ten sessions, and the two readers
  share one login (`ducklake_telemetry_reader.tf:80-83`).
- A5 After an error. After a failed read the structured reader reopens its connection only when the error text matches a
  list of dead-connection phrases (`ducklake_runtime.py:371-393`, used at `handler.py:184-190`); the list has no
  out-of-memory phrase. Before each read it also runs a probe on the open connection, `SELECT 1`, or a catalog count after
  a read was cut off by its deadline, and reopens if the probe raises (`ducklake_runtime.py:396-402`,
  `ducklake_event_reads.py:451-463`). A read deadline answers a typed 504 ten seconds before the function would time out
  (`src/common/ducklake_read_deadline.py`).
- A6 Query form. `src/common/ducklake_event_read_sql.py:38-89`: every verb but two first builds de-duplicated copies of
  each table it uses, then a conflict report comparing whole rows for keys held more than once, then its own logic. The
  two are `session_tree_rows`, which returns raw rows, and `telemetry_health_count`, which reads the catalog only.
  `PERSONA_RUNS_SQL` (`src/common/ducklake_event_read_verbs.py`, the `tkeys` step above line 188) builds, for every
  session in the window whether or not it ran a persona, an ordered list of structs naming every transcript row, and joins
  the persona runs to it afterwards. `TREE_ROWS_SQL` (`ducklake_event_read_sql.py:310-327`) sorts the whole tree and
  counts it for every page, then applies LIMIT and OFFSET.
- A7 Writer. `src/telemetry/append.py:239-258` builds `MERGE ... USING (VALUES ...)` with one `CAST(? AS type)` per cell;
  `execute_prepared` (326-344) runs one statement per table. The MERGE also refuses a row that differs from a stored row
  under the same key (Decision 207). Row checking is in `prepare_batch` (280-323), before the transaction.
  `src/common/ducklake_telemetry_txn.py:111-138` starts the `commit_ms` clock before BEGIN and stops it after COMMIT.
- A8 Transcript reader. `src/lambdas/ducklake_telemetry_content_reader/masked.py:91` masks a row's whole payload, then
  line 95 cuts the requested page out of it; `_fill` (136-149) and `slice.py:78` do the same per row, and `search.py:103`
  does it for every row of a session below a size cap on each search, until the time left runs low. Search reached main
  on 2026-12-22 after the week measured here, so no E-row covers it. Whole-payload masking before paging is required by
  Decision 239 clause 2. `_cost` (110-111) encodes each row twice to budget the answer. Masking is thirteen patterns run
  one after another (`src/sensitive_values/engine.py:36-43`). The writer runs the capture profile over staged transcripts
  as a tripwire (`src/common/ducklake_telemetry_ingest.py:106-117`).
- A9 Storage. Every telemetry table is partitioned by the calendar day of the root session's start (Decision 199 clause
  2). A gated merge ticks every two to six minutes and runs at 60 commits or 30 minutes; a six-hourly merge is the floor
  (`terraform/personal/ducklake_maintenance_telemetry.tf:17-20, 39-40, 70-91`). The weekly cleanup runs on Sunday
  (108-109). Its closing check reads every column of every row at a snapshot, one statement per table
  (`src/common/ducklake_gc_verification.py:61-90`), after deletion has happened (`src/common/ducklake_gc_ops.py:172-221`).
- A10 Alarms. Structured reader and writer errors: Lambda `Errors` plus `Url5xxCount` (`ducklake_telemetry_reader.tf:136-175`,
  `ducklake_telemetry_writer.tf:199-240`). Transcript reader errors: Lambda `Errors` only
  (`terraform/bootstrap/telemetry_content_reader.tf:197-213`). `Url5xxCount` counts requests to the Function URL, which CI
  uses; agent sessions come through API Gateway; no alarm in `terraform/` reads an API Gateway error metric or a throttle
  metric. The handlers catch exceptions and return a 500, which Lambda does not count as an `Error`. Slow reads: a call of
  100 s or more in two of four 15-minute periods (`ducklake_telemetry_reader.tf:190-200`). Writer: hourly p95 of the write
  transaction above 12 s for three hours, and a commit retried three times (`ducklake_telemetry_writer.tf:256-294`).
  Upkeep has nine alarms (`ducklake_maintenance_telemetry.tf:137-373`). Four touch the cleanup or any maintenance verb: the
  breaker (`MaintenanceBreakerTrip`, emitted when the handler catches an error raised by a guard or by the closing check,
  `src/lambdas/ducklake_maintenance/handler.py:604-605`; a process killed for memory or time does not reach that line);
  a referenced file found missing (`GcReferencedMissing`, emitted at `ducklake_gc_ops.py:200`); cleanup liveness (datapoints
  of `GcDeletedSnapshots`, emitted at line 177; the closing check is at line 221); and the merge gate being unable to read
  its metrics. The rest: merge failure, merge liveness, merge duration (over 450 s), files after merge above 7 x 1,369 =
  9,583, and catalog statistics rows above 2 x 37 x 48,262 = about 3.6 million. The structured reader also has the
  `telemetry-arrival` workflow, which goes red when it cannot read.
- A11 Demand. The arrival check walks back in seven-day windows, up to 56 days, until each merged commit's session is
  found (`scripts/telemetry_verify/session_presence.py:222-242`, `config/telemetry/arrival.yaml`). It runs when main's CI
  completes and every 12 hours. The daily monitor covers trees of the last 28 days that went quiet that day, calls ten of
  the 18 verbs, re-derives the answers of eight of those and compares them (`scripts/telemetry_verify/monitor.py:1-14,
  33-52`; at most 3,000 calls a run). The rollups over a window and the persona listing are not among them. The persona
  comparison reads one tree per root session and then up to four transcript rows per persona run, one call each
  (`scripts/persona_contracts/findings_read.py:34, 75-87, 134-145`). Who waits: a pull request has two required checks,
  `pr-validate` and `terraform-validate` (`terraform/github/repo.tf:102-110`), and no telemetry job is one of them. The
  arrival check starts after main's CI, golden replay after a deploy, and the others on a schedule; no merge or deploy
  waits for any of them. Agents wait for the reads they make themselves (E5, second group, 7,964 s in the week; it also
  holds unattended persona comparisons, whose share was not measured). Writes hold nobody up: passes are detached, and the
  last one runs in the session-end hook once the agent has finished, within 50 s
  (`.claude/hooks/session_end_log_turn.py:1-10`). With under 20 s left before sending it hands over to a detached pass,
  which is lost if the container ends first (inferred). When it runs out of time while sending, or the writer keeps
  failing, it ends `stopped` (`scripts/telemetry_capture/runner.py:187-216, 341`), prints nothing, and nothing tries again
  (hook, line 79); what earlier passes sent is kept.
- A12 Version pin: DuckDB 1.5.4, DuckLake format v1.0 (`config/lambda/ducklake/version.yaml`). `ducklake_runtime.py` is in
  eight code packages, deployed as nine functions, the ops reader and ops writer among them (`functions:` in
  `src/lambdas/*/manifest.yaml`).
- A13 Size, as non-blank non-comment lines (`grep -cvE '^\s*(#|$)'`): structured reader 1,653 in 6 files; transcript reader
  1,322 in 12, masking included; writer kernel `src/telemetry/` 1,253 in 8 plus 2,775 in 15 for `ducklake_telemetry_*` and
  its handler; capture 3,632 in 23 plus 3,186 in 17 for its client; of that, `transcript.py` and `record_turn.py` are 448;
  masking 156 in 4; row checking (`src/telemetry/gate.py`, `src/row_rules/`) 625 in 3; shared runtime 359 in 1; maintenance
  3,235 in 17; consumers 4,524 in 21. Test files, as `grep -rlE '<pattern>' tests --include=*.py`: 78 for
  `ducklake_telemetry_reader|ducklake_event_read|ducklake_read_deadline`; 31 for
  `ducklake_telemetry_content_reader|ducklake_content_read_verbs|ducklake_event_content`; 167 for
  `turn_capture|telemetry_capture`; 23 for `sensitive_values`; 41 for `row_rules|telemetry\.gate|telemetry import gate`.
- A14 Build and delivery are Python-only today: `docs/contracts/build-lambda.yaml` pins one Python runtime and the CI
  workflows have no compiled-language step. Only the operator can deploy the transcript reader (Decision 239).
- A15 Thresholds already on record. `docs/contracts/storage-substrate.yaml:371-390` (rec-4218) keeps one commit per request
  and names three triggers for reopening it: data files a day above what merging folds; a merge pass above 450 s; the
  catalog's statistics rows growing three weeks running despite merging. Each says the alternative is then batching in the
  client, or inlining with a scheduled flush, "never staging". It rejects a landing area in S3 as staging under Decision 84
  I-4; Decision 304 allows one bounded staged object. Decision 107 turned inlining off for every table.

### Measurements (E-rows; gathered 2026-12-22, not repeatable by you)

[live] is production over 2026-12-15T20:00Z to 2026-12-22T20:00Z from function logs and metrics, unless a row says
otherwise. [lab] is a local container with four x86 cores and a made-up lake shaped on a real day, read with the deployed
code, one thread and the 300 MB limit unless a row says otherwise. p50, p95 and p99 are percentiles.

- E1 [live] Structured reader: 25,999 calls; 375 ms p50, 1,567 p90, 7,724 p95, 15,502 p99, 51,910 max; 30,129 s in all.
  44 calls over 29 s. 25,905 answered 200 (25,715 reads, 187 `describe`, 3 connection checks), 33 answered 500, 27 answered
  413, 34 answered 400, none answered the 504 of A5. 30 more
  calls were throttled, 2 to 15 a day on five days.
- E2 [live] Structured reader by connection: 25,404 calls on an open connection, p50 370 ms, p95 3,409; 374 calls that
  opened one, each the first in a new environment, p50 15.7 s, p95 36.6 s, of which connecting p50 11.5 s, p95 12.5 s; 221
  calls that needed none, p50 9 ms.
- E3 [live] Structured reader memory by answer size (calls; function memory p50 / p95 / max MB; ms p50 / p95):
  under 100 KB 16,706; 478 / 594 / 616; 347 / 2,051. 0.1-1 MB 7,062; 450 / 606 / 616; 377 / 10,514. 1-3 MB 1,244;
  442 / 606 / 616; 485 / 8,626. 3-6 MB 960; 454 / 606 / 617; 570 / 7,482. Over 6 MB 27; 490 / 605 / 605; 2,439 / 10,042.
  Answers: p50 26 KB, p95 2.5 MB, max 13.5 MB, 8.9 GB in the week.
- E4 [live] All 33 of the 500s are `OutOfMemoryException`: 3 on 2026-12-16 and 30 on 2026-12-22, most of those in 15
  minutes on three workers. In the lab, after some of these failures about 200 MB stays held and every later data read on
  that connection fails; reopening the connection clears it.
- E5 [live] Structured reader by the workflow running at the time (inferred from overlap in time; the log line names no
  verb or caller; calls / seconds / answers): daily monitor 12,996 / 6,259 / 1.87 GB; none of the workflows below, so
  agents and manual reads, 7,839 / 7,964 / 6.05 GB; golden replay 2,581 / 3,166; arrival check 1,479 / 10,948 / 0.52 GB,
  with 28 of the 44 calls over 29 s; causal chain 755 / 1,362; persona send 311 / 398; deploy checks 38. Sixteen
  hand-timed calls for one day with 177 root sessions, round trip in seconds, first / second: root sessions 3.27 / 1.51;
  sessions_window 1.61 / 1.63; model_usage_rollup 1.37 / 1.45; tool_use_rollup 2.11 / 2.22; session_startup_baseline 1.51
  / 1.48; session_tree_rollup 1.36 / 1.38; friction_signature_counts 1.37 / 1.36; telemetry_health_count 0.73 / 0.73.
- E6 [live] Writer: 18,030 calls; 200 ms p50, 2,213 p95, 16,855 p99, 37,916 max; memory p50 316, max 481 MB. By verb:
  append 8,678, describe 7,590 (median 2 ms, 69 s in all, inside the function), staged ingest 958, project registration
  512, blob checks 195, tenant registration 73, all others 24. Answers: 18,024 of 200 and 6
  of 400, none of 500; 9 more calls were throttled. Appends on an open connection: 8,367 calls, 6,416 s in all,
  6,291 s of it inside the write transaction and 125 s in everything else the function does (request parsing, row
  checking, answering); p50 477 ms, p95 2,433, p99 4,517. Appends on a new connection: 311 calls, 5,503 s in all, 253 s
  inside the write transaction; p50 17.4 s, p95 23.6 s. Caution: turning Python values into statement parameters happens
  INSIDE the write transaction, so the 125 s is not the whole of Python's share (E12).
- E7 [live] `commit_ms` by rows in the append, p50 / p95: 0-2 rows 186 / 231; 2-10 432 / 839; 10-50 482 / 1,251; 50-200
  1,169 / 2,996; 200-500 2,828 / 6,315; 500-1,000 5,837 / 12,429. Total seconds of append time by rows: 0-10 3,975; 10-50
  3,794; 50-200 2,705; 200-500 1,261; over 500 182. 6.7 percent of appends were on an open connection and over 2 s. Over
  eight weeks from 2026-10-27 the weekly median of `commit_ms` stayed between 415 and 493, and its weekly p95 fell from
  4,766 to 2,326. No commit-conflict retry in eight weeks.
- E8 [live] Volume. Rows added a day over the week: observations 17,900-44,400, average 30,500; transcripts 20,100-54,400,
  average 40,500; session rows 580-1,220, average 835; agent rows 290-730, average 465. Rows per append p50 17, p95 175,
  max 946. 7,198 appends came from agent sessions and 1,480 from CI. Append bodies total 494 MB on open connections plus
  16 MB on new ones, p50 17 KB, p95 346 KB, max 1.85 MB. Staged ingest added 169,876 transcript rows whose size was not
  measured (about 2 KB a row in the lab). Commits a day about 1,370 on average and 2,239 at most. Data files a day were
  not measured in production: a commit writes more than one, and the 1,369 a day that sizes the alarm in A10 was read on
  the smoke catalog in October. Of 213,847 observations sent, 213,508 were new.
- E8b [live] Growth. Stored on 2026-12-22: 1,717,808 observations, 1,280,432 transcripts, 30,422 session rows and 17,553
  agent rows, since the first production rows of late October. At E8's average daily rates the total doubles in roughly
  six weeks with no change in daily volume; events are append-only and nothing deletes them. By week from 2026-10-27 to
  12-15 (the last one short): commits 4,312, 2,511, 3,549, 9,682, 6,159, 9,086, 4,669, 7,411; structured reader calls
  5,090, 3,735, 7,512, 12,319, 8,182, 24,420, 33,306, 21,448, and busy thousand seconds 11.7, 9.7, 24.1, 44.9, 12.3, 23.0,
  24.5, 26.6; transcript reader calls from 11-24 7,940, 16,512, 12,134, 3,713. Weekly commits averaged 5,014 over the
  first four of those weeks and 6,831 over the last four, 1.36 times as many; on the same comparison structured reader
  calls rose 3.05 times and its busy seconds 0.96. The swings are large: demand follows how much agent work the operator
  runs that week.
- E9 [live] Upkeep. Merges 21-44 a day, longest 17-61 s. Files after a merge 26 on 2026-10-26, 329 on 2026-12-21; before a
  merge at most about 420-650. Maintenance memory p95 1,027 MB, max 1,536 (its limit). Weekly cleanup: on 2026-11-29 it
  failed twice and then passed; on 2026-12-06, 12-13 and 12-20 every attempt failed, by `Runtime.OutOfMemory` (after 95 to
  201 s on the last two Sundays) or once at the 900 s limit, each time after the deletion metrics were emitted. That the
  closing check is the failing step is inferred from that order. [recorded in rec-3908] The cleanup's liveness alarm has
  read OK since 2026-11-01 and nobody was told; alarm history itself could not be read for this map.
- E9b [lab] The closing check's statement alone, on a local disk, peak process memory: 94,811 rows 246 MB; 284,431 rows
  376; 948,101 rows 504-600. Nearly all of it is the transcripts table, and it moved with the largest stored block of
  transcript text (50 MB against 226 MB uncompressed), not with the total; the engine's file cache made no difference there.
  [recorded in rec-6555 by its planner] With the made-up data served over HTTP the unchanged check peaked at about 1,770 MB,
  and at about 640 MB, with the same result, once the file cache and read-ahead were off and a 512 MB limit was set. The
  planner infers that production fails for that reason. The size of production's stored blocks was not measured.
- E10 [live] CI minutes in the week: arrival 420 (240 runs, 97 failed; of the 96 whose logs were read, 94 failed on
  one and the same merged commit, whose session id was mistyped so its session counted as missing (rec-6361, closed), and two
  because the structured reader had run out of memory), persona send 308, function deploys 194, golden
  replay 130, daily monitor 117, causal chain 95; 1,264 in all. One persona comparison over four days took 53-57 minutes of
  calls made one at a time (2026-12-03).
- E10b [live] Transcript reader, daily metrics 2026-12-01 to 12-21: 53 to 5,001 calls a day on 16 active days; p50 154-496
  ms, p95 257-2,608, max 13-18 s in a new environment; throttled on nine days, 2 to 744 times; peak concurrency 1. In the
  week of E1: 5,248 calls, 2,570 s in all, and 259 throttled. How many of its calls answered 500 was not read (rec-6463
  reports that whole-session reads do).
- E11 [live] Running cost, USD a month at list price before free allowances, from the week's figures. Functions: writer
  3.08, structured reader 2.20, maintenance 1.34 (it also tidies the ops tables), transcript reader 0.19; about 6.80 in
  all, from about 94,000 GB-seconds a week at 0.0000166667. Monitoring: telemetry's custom metrics about 3.30 (26 series,
  billed by active hour) and 17 alarms about 1.70; log ingestion under 0.20. Catalog database, shared with the ops tables:
  about 10 in October on Neon; awake all day it comes to at least 19 for compute (its smallest size, 0.25 of a compute
  unit, at 0.106 an hour per unit for 730 hours, neon.com/pricing; the size in use was not read), and Decision 253 puts
  its RDS successor at about 20. Use 20 for either; it is paid whatever becomes of the tables. CI: 0, because standard
  runners are free for a public repository; the same 1,264 minutes a week (E10) would be about 33 at the 0.006 a minute a
  private repository pays. Not measured: S3 storage and requests for telemetry alone (about 1,370 commits a day, each
  writing more than one file before merging), data transfer, and what an agent's larger answers or retries cost in model
  usage.
- E11b [recorded in November in the project's own usage analysis, which is not in this repository] Cost of making a change
  here. One planned change (a plan, its reviews and its build) has averaged about 50 USD of model usage at API list price,
  most of it planning; it is covered by a flat-rate subscription, so it is not a cash charge. Size: 239 feature merges
  from 2026-11-20 to 12-22 added a median of 90 lines of code and 190 of tests; the largest tenth added at least 499 and
  628. PRICING RULE, a yardstick set for this audit and not a measurement; say so if you depart from it. Every row that is
  not about language is priced by its effort, in planned changes: XS 0.1, S 0.3, M 1, L 3, or more where you list the
  plans it takes. Every language row (rungs 3, 4 and 5) is priced by lines of code to write (take `lines_to_replace`;
  tests are not counted) divided by 500 for the low estimate and by 90 for the high one, plus one for a compiled build and
  delivery channel where none exists. Added upkeep a year, in planned changes: one for rung 3 or 4, for a long-running
  service or for stored results; two for another engine, another store or `language_everything`; none for a newer version
  of what is there.
- E12 [lab] One append, 1,000 observations of 48 columns (312 KB): JSON decode 1.6 ms, request parsing 32, row checking 73,
  MERGE 2,301, COMMIT 10. 20 rows: MERGE 50 ms; 200 rows 369; 2,000 rows 4,818. 1,000 transcripts of 27 columns: parsing 89,
  checking 59, MERGE 2,380, COMMIT 7. Splitting the 1,000-row MERGE: EXPLAIN alone 2,663 ms; EXPLAIN of only its VALUES list
  2,389; parsing the SQL text 223; converting 48,000 Python values 942 (measured as one list, a stand-in for binding).
- E13 [lab] The same MERGE with the rows passed three ways, ms, on DuckDB 1.5.4 | 2.0.1. 200 observations: one parameter per
  cell 480 | 281; one JSON document 57 | 36; one list per column 314 | 33. 1,000 observations: 2,195 | 1,468; 115 | 66;
  1,235 | 55. 1,000 transcripts: 1,822 | 1,013; 82 | 106; 1,389 | 82. 20 observations on 1.5.4: 47; 26; 50.
- E13b [lab] Persona listing on a 7-day lake at 1x volume. All personas, one day: 0.93 s, 6.78 MB answer. One persona, one
  day: 1.05 MB. Three and seven days, one persona or all: out of memory. With a 600 MB limit: all personas, three days,
  passes with a 20.3 MB answer; seven days fails. With 1,200 MB: seven days passes, 47.4 MB answer, 1,155 MB of process
  memory.
- E14 [lab] DuckDB 2.0.1 on the same lake and the same 300 MB: all personas, three days, passes in 2.72 s with a 20.3 MB
  answer; one persona, three days, 1.62 s and 3.16 MB. Over seven days, three other verbs took 0.63 to 1.03 times
  their time on 1.5.4; the persona listing over one day took 1.4 times. Not
  tried: production data, S3, the newer catalog format, the size of the deployment package.
- E15 [lab] Python's share of a structured read, measured through the handler on a warm process, one day, two runs:
  sessions_window 5-7 of 263-334 ms; tool_use_rollup 3-4 of 431-613; persona listing 9-14 of 374-553. The first call in a
  process adds about 70-80 ms of Python, and in E15b's one-call processes Python took 80-390 ms at every size.
- E15b [lab] Growth: ONE UTC day held at 1, 3, 10 and 30 times today's rows (1x is 41,000 observations and 52,550
  transcripts, 115 MB: a busy day, about 1.3 times the week's average; 30x is 3.4 GB). Seconds at 1x / 3x / 10x / 30x,
  then process memory at the largest size that passed: sessions_window 0.59 / 0.90 / 2.41 / 10.11, 439 MB, answer 5.87 MB
  at 30x; session_tree_rollup 0.46 / 0.75 / 2.30 / 7.36, 405; model_usage_rollup 0.51 / 0.94 / 2.66 / 9.73, 399;
  tool_use_rollup 0.98 / 2.14 / 6.62 / out of memory, 437; telemetry_orphan_counts 0.61 / 1.27 / 4.39 / out of memory,
  408; persona listing for one persona 0.79 at 1x, out of memory at 2x and above. DuckDB 2.0.1, same limits, 1x / 3x /
  10x: the persona listing passes at every size, 0.79 / 1.34 / 5.67 s with answers of 1.05 / 3.16 / 10.54 MB; the others
  are within a third of 1.5.4 except the smallest runs. DuckDB 1.5.4 with 800 MB and four threads, 10x: tool_use_rollup
  2.91 s (762 MB), orphan counts 1.97, the other three 0.89 to 1.25; the persona listing still runs out of memory at 3x.
  Hand-timed production round trips (E5) are two to three times the lab time at 1x.
- E15c [lab] `session_tree_rows` on a tree of 1,954 rows: each page takes 0.19-0.23 s whatever its size or offset, so
  reading the tree takes 3.59 s at 100 rows a page, 0.85 at 500 and 0.20 at 2,000.
- E16 [lab] Masking with the transcript reader's profile: 2 KB 0.39 ms; 64 KB 10.5; 1 MB 226; 4 MB 1,046. One 2 MB sample,
  the same thirteen patterns: Python 546 ms, Rust (the `fancy-regex` crate) 254 ms, neither tuned. No pattern dominates. The
  patterns use look-around, which linear-time engines of the RE2 family do not support.
- E17 [lab] Capture on one real 4.5 MB, 649-line transcript: first pass 0.08 s, repeat pass 0.10, final pass 0.39 (it parses
  twice); about half of the final pass is regular-expression substitution. Decoding every line as JSON: Python 21 ms, Rust
  (`serde_json`) 7 ms. Importing the client takes 130-170 ms per pass.
- E18 [lab] Capture as one transcript grows, final pass and process memory: 4.5 MB 0.36 s, 74 MB; 13.5 MB 1.50 s, 218 MB;
  44.8 MB 6.0 s, 687 MB; 112 MB 13.8 s, 1,692 MB. The larger files repeat the first with new ids. The distribution of real
  transcript sizes was not measured.
- E19 [published, read 2026-12-22] DuckDB 2.0.0 (long-term support) was released 2026-10-21, 2.0.1 on 2026-11-20, and
  2.0.2 is planned for 2027-01-13; 1.5 reaches end of life on 2027-03-01 (duckdb.org/release_calendar). 2.0 adds
  asynchronous Parquet reads issued by a separate pool, a new default parser and a client-server protocol
  (duckdb.org/2026/10/21/announcing-duckdb-200, duckdb.org/2026/07/31/asynchronous-io). DuckLake 1.1 shipped the same day;
  its 2.0-line extension still reads and writes 1.0 catalogs and migration is opt-in; it adds pruning, compaction windows
  and a sort order declared in CREATE TABLE (1.0 already had ALTER TABLE ... SET SORTED BY)
  (ducklake.select/2026/10/21/ducklake-11). Lambda SnapStart supports Python 3.12 and later. [recorded in rec-3791] DuckDB
  1.5.4 has a race in parallel window functions: 37 of 1,500 connections failed at two threads, none on 1.5.6; one thread
  avoids it.
- E20 [prior audit, 2026-11-15] Verdicts: engine `keep_and_tune`, HYPOTHESIS, with "Revisit if, after OPT-01 and a
  cold-connect row, warm writes still exceed their 2,000 ms budget" and the remark that the work "would be milliseconds on a
  row store"; language `keep`, CONFIRMED, on a share of 0.8 to 1.7 percent of function time; compute `keep_and_tune`,
  HYPOTHESIS. Its OPT-01 concerns the ops tables, not telemetry. Its rows that touch this audit and were not found built on
  2026-12-22: OPT-03 (move to 2.x), OPT-07 (SnapStart; about 32 USD a month for four functions by its estimate), OPT-08
  (keep-warm schedule), OPT-12 (cache the handshake). The 2,000 ms budget is Decision 82's, and Decision 214 makes a warm
  writer p95 above it for two 7-day windows running, after tuning, a trigger to re-decide the catalog. Whether that clause
  covers the telemetry writer is for you to read. On connecting, for all the DuckLake functions
  (`audits/ducklake-api-latency-442ff085.yaml:110-117, 274-279, 1772-1790`): attaching took 15.5 s in a new process and 0.49 s
  in the same process seconds later, with the catalog 2-4 ms away. That audit concluded that the time is the loading of native
  libraries and extensions, that any host language would pay it, and that the RDS move changes nothing material. Which step
  takes the time was not broken down (rec-5042).

What the evidence does not hold, so that you do not infer it: per-verb production latency; production memory split between
engine, extensions and Python; the size of files on S3; the distribution of transcript sizes; how often a last capture
pass is cut off; anything on arm64; any measurement of rows kept in PostgreSQL; any figure for a long-running service.

## 11. EMPIRICAL PASS

Not applicable: Section 10 is the sample, and Section 5 forbids further measurement. Apply this counterfactual to every
E-row you lean on: "would this figure look the same if the cause I am naming were absent?" If yes, the row does not support
the cause; say so and lower the confidence.

## 12. METHOD

- P1 Setup (Section 5). Read Section 10 once in full.
- P2 Read the code behind every A-row you will rely on, S1 to S6. Record stale anchors.
- P3 Q1, with DD-A. Then Q2 with DD-B and DD-C, Q3 with DD-D, and Q4.
- P4 Draft `optimisation_inventory` from Q1-Q4. Remove overlap: two rows that remove the same cost share an
  `alternative_group`.
- P5 Q5 and Q6 together, part by part, on what is left after those rows. Do the arithmetic before choosing a verdict or a
  band.
- P6 Q7 and Q8.
- P7 Dedup every finding and every inventory row's owner (Section 13).
- P8 Adjudicate C1-C19, then rate the rubric.
- Effort: Q2 to Q4 deserve at least as much of it as Q5 and Q6. O1 comes first.
- P9 Challenge yourself: for each Q5 row write the strongest case for the opposite verdict in one sentence and keep it in
  `strongest_counter_case`. For each finding rated high or critical, look for the compensating control you missed.
- P10 Severity, then maturity, then the summary and the report, LAST.

## 13. DEDUP DISCIPLINE

Before filing any finding, and before setting `owner_state` on an inventory row, search the ownership surfaces: the roadmap
(`docs/ROADMAP-PLATFORM.yaml`, `tier_items[]` and `candidate_decisions[]`), `docs/DECISIONS.md`, and open recs with
`bin/venv-python -m scripts.recs_related --terms "<terms>" --limit 20 --table`. To read recs in full (ids comma-joined):
`bin/venv-python -c "from src.common.ducklake_reader_client import make_reader, fetch_recs_by_ids; import json,sys; print(json.dumps(fetch_recs_by_ids(make_reader(), sys.argv[1].split(','))[0], default=str, indent=1))" rec-6537,rec-6518`.
At most 30 runs of these two commands in total, the Section 5 probe included -- do NOT exceed. They use the ops reader,
not the telemetry reader. IF one fails, retry once; if it still fails, or the cap is reached, apply Section 5 step 2's
degraded rule to what is not yet deduped. Search once a topic, not once a finding: one search can serve several findings
and inventory rows.

Record `dedup_search_terms` and `dedup_hit_count` on the finding. A hit is an item whose text you judge to OWN the defect,
not any returned row. A hit means a sufficiency assessment or a rejection, never a fresh discovery. A `novel` finding
without a recorded negative search is a HYPOTHESIS.

Already owned on 2026-12-22 (check the present status; judge whether the stated remedy is sufficient, do not rediscover; this
list comes from keyword searches and may be incomplete; besides those said below to have a merged plan, rec-6105, rec-6483,
rec-6272, rec-6274, rec-6276 and rec-6277 have one):
- rec-6543: the structured reader keeps a damaged connection after running out of memory; its merged plan is
  `docs/plans/PLAN-telemetry-reader-oom-recovery.yaml`. rec-6557: the same for the
  transcript reader.
- rec-6537: the persona listing runs out of memory over more than one day. rec-6518: its answer exceeds 6 MB. The remedy
  being planned is a count in the listing and a separate one-run read for the keys.
- rec-6555: the weekly cleanup's closing check; its merged plan
  (`docs/plans/PLAN-telemetry-cleanup-read-check-memory.yaml`) bounds its memory and keeps it a read of every value.
  rec-3908: no alarm on a maintenance crash or timeout. rec-3943: measuring stored bytes separately from the cleanup.
- rec-4223: the production catalog's move to RDS; rec-5058: guard rules that must land before it.
- rec-5291: move the telemetry writer off MERGE to a conflict check plus INSERT, then turn on inlining per table (it records
  that a MERGE never inlines on 1.5.4 and an INSERT does). rec-4221: per-request commits against landing batches in S3 and
  folding them in on a schedule.
- rec-4810: move to DuckDB 2.x. rec-3791: 1.5.4 to 1.5.6. rec-5182 and rec-4493: choose the engine's threads from a
  measurement and size them against its memory limit. rec-4492: functions that set no writable spill directory. rec-4298:
  reopening a connection the engine has declared invalid (A5's list already holds that phrase).
- rec-6276: masked search over several days in the transcript reader; one-session search (rec-6272) and the slice verb
  (rec-6274) are on main. rec-6463: the whole-session transcript read answers 500. rec-6105 and rec-6483:
  changes to the masking patterns, which alter the count in E16.
- rec-4474: slow window reads over many small files. rec-5042: cold connect. rec-5155: reserved concurrency. rec-5157: reads
  that run to the timeout.
- rec-5185: alarms on reader errors, timeouts and p95. rec-4482: a warm wall-time metric for the writer. rec-4706: the
  reader's log line names no verb. rec-6277: agents reading the cause of a failed call. rec-5186: a latency assessment in
  planning.
- rec-4438: a stored table of the daily monitor's results. rec-4071: engine tests against a real DuckLake in CI.
- Roadmap: T2.18 (maintenance, in progress), T2.52 (stored derived results, deferred past the first release), T1.9 (service
  levels and alarms for the functions, deferred).

DO NOT FLAG (deliberate constraints). You may assess what one costs, and in Q3, Q5 and Q6 you may recommend reopening one,
by its number and with evidence. You may not report its existence as a defect:
- Events are append-only and state, duration and cost are derived when read (Decision 199).
- A row that conflicts with a stored row is refused, and rules are enforced at write (Decisions 207, 210).
- DuckLake is the sole backend, reads and writes go through named verbs, and there is no write buffer outside the warehouse
  (Decisions 84, 284).
- Transcript text is masked inside the function, over the whole payload before paging, and only the operator deploys that
  function (Decision 239).
- Agents reach the DuckLake verbs only through the signed API and have no direct S3 access (Decisions 255, 256).
- The catalog moves to RDS PostgreSQL (Decision 253).
- Capturing less, or later, needs a human gate (Decisions 305, 306).
- Maintenance is a singleton, runs no agent, and its deletion guards fail closed (Decision 284).
- Inlining is off for every table (Decision 107).
- Catalog egress is a budget, so connections are reused and the catalog stays compacted (Decision 88).
- Each catalog login has a fixed number of sessions, which bounds how many copies of a function may run (Decision 230).
- One AWS region (Decision 202). The 500-line file limit (Decision 128). `deferred_post_mvp` roadmap statuses (Decision 93):
  recommending that an item be pulled forward is allowed, as an inventory row, or as a finding with `change_type: rescope`
  where a defect rests on it.

## 14. OUTPUT

Write `audits/telemetry-read-write-<sha>.yaml`:

```
audit:
  meta: {audited_commit: <sha>, base_branch: main, model: <your self-reported model name, free text>,
         methodology_version: 1, scope_surfaces: [S1, S2, S3, S4, S5, S6],
         degraded_dedup: false, web_unavailable: false, web_lookups_used: 0,
         contract_notes: "", stale_anchors: []}
  question_answers:
    - {q: Q1, verdict: attributed|partially_attributed|unattributed, basis: [<finding or inventory ids>], prose: ""}
    - {q: Q2, verdict: configuration|query_shape|engine_limit|error_handling|capacity|mixed|undetermined, basis: [],
       prose: ""}
    - {q: Q3, verdict: necessary|reducible_within_contracts|reducible_only_by_reopening_a_constraint|undetermined,
       basis: [], prose: ""}
    - {q: Q4, verdict: fits|avoidable_by_tuning|needs_redesign|inherent|undetermined, basis: [], prose: ""}
    - {q: Q5, verdict: keep|keep_and_tune|upgrade|replace_component|replace|undetermined_needs_experiment,
       language_verdict: <same enum>, basis: [], prose: ""}
    - {q: Q6, verdict: already_passed|within_10x|beyond_10x|not_volume_driven|undetermined, basis: [], prose: ""}
    - {q: Q7, verdict: sufficient|partial|insufficient, basis: [], prose: "",
       external_checklist: [{property: EC1, rating: met|partial|missed, missed_on: [], counts: yes|no,
                             evidence: ""}]}                                                 # EC1..EC12, all twelve
    - {q: Q8, answers: [{question: "", answer: "", basis: [<finding or inventory ids>]}]}
  candidate_adjudication:                                                                    # C1..C19, all nineteen
    - {candidate: C1, outcome: finding|opportunity|holds-no-action|false|covered|undetermined, refs: [<ids>], note: ""}
  attribution:
    - {surface: S1|S2|S3|S4|S5, situation: "", layer: <Q1 layer enum>, time_share: "", sets_peak_memory: yes|no|unknown,
       arithmetic: "", sources: [<E and A ids>], confidence: CONFIRMED|HYPOTHESIS}
  failures:                                                                                  # M1..M7, all seven
    - {failure: M1,
       cause: configuration|query_shape|engine_limit|error_handling|capacity|mixed|undetermined|no_failure,
       mechanism: "", limits_involved: "", smallest_fix: "", owner: <rec id or null>,
       owner_sufficient: yes|partly|no|n/a, sources: [], confidence: CONFIRMED|HYPOTHESIS}
  demand:                                                                                    # D1..D8, all eight
    - {source: D1, weekly_seconds_now: {functions: 0, ci: 0, capture: 0}, avoidable_seconds: {functions: 0, ci: 0, capture: 0},
       least_work_that_proves_the_same: "",
       verdict: necessary|reducible_within_contracts|reducible_only_by_reopening_a_constraint|undetermined, constraint: "",
       sources: [], confidence: CONFIRMED|HYPOTHESIS}
  design_fit:                                                                                # F1..F7, all seven
    - {element: F1, objective: O1|O2|O3|O4|O5, verdict: fits|avoidable_by_tuning|needs_redesign|inherent|undetermined,
       breaks_at: "", limit_hit: "", change: "", sources: [], confidence: CONFIRMED|HYPOTHESIS}
  replacement:                                                                               # the eight Q5 parts
    - {part: "", verdict: keep|keep_and_tune|upgrade|replace_component|replace|undetermined_needs_experiment,
       ground: tipping_multiple|waiting|trigger|none, measured_share_now: "", residual_after_fixes: "", cost_now_usd_month: 0,
       max_cost_saving_usd_month: 0, fixes_assumed: [<OPT ids>], max_gain: "", alternative: "",
       ladder_rung: 1|2|3|4|5|n/a, why_not_lower_rung: "",
       migration_cost: {lines_to_replace: 0, test_files: 0, contracts: [], functions_reached: [], effort: XS|S|M|L, note: ""},
       what_is_lost: "", cheapest_deciding_experiment: "", result_that_flips_verdict: "", strongest_counter_case: "",
       confidence: CONFIRMED|HYPOTHESIS}
  tipping_points:                                                                            # the ten Q6 rows
    - {part: "", alternative: "", driver: daily_volume|transcript_size, other_driver: "",
       limit_multiple: "", limit_hit: "",
       saving_today_usd_month: "", one_off_cost_usd: "", added_upkeep_usd_year: "", saving_needed_usd_month: "",
       cost_payback_multiple: "", time_payback_multiple: "", tipping_multiple: "",
       band: already_passed|within_10x|beyond_10x|not_volume_driven|undetermined, time_comes_first: yes|no,
       when_at_present_growth: <text or null>, arithmetic: "", cheaper_fixes_assumed: [<OPT ids>],
       non_volume_triggers: [{trigger: "", what_it_changes: ""}],
       watch: {signal: "", recorded_today: "yes: <where>|no", act_at: ""}, deciding_measurement: "",
       confidence: CONFIRMED|HYPOTHESIS}
  optimisation_inventory:
    - {id: OPT-01, findings: [<finding ids>], recommended: yes|no,
       surface: S1|S2|S3|S4|S5|S6|shared, objective: O1|O2|O3|O4|O5,
       mechanism: "", est_saving: {what: "", basis: ""}, effort: XS|S|M|L, monthly_cost_usd: 0,
       risk: low|medium|high, risk_note: "",
       alternative_group: <label or null>, prerequisites: [<OPT ids>],
       owner_state: none|in-progress|not-in-progress, owned_by: [], owner_delivers_saving: yes|partly|no|n/a,
       reopens_decision: <number or null>, after_rds_move: holds|changes|falls_away|unknown,
       confidence: CONFIRMED|HYPOTHESIS}
  per_surface_assessment:
    - {surface: S1, maturity: frontier|strong|solid|nascent, strengths: "", top_gaps: [<finding ids>]}
  rubric_ratings:
    - {surface: S1, dimension: VD1, rating: strong|adequate|weak|absent|n/a, evidence: "file:line|E or A id", note: ""}
  findings:
    - {id: TRW-01, surface: S1|S2|S3|S4|S5|S6|shared, affected_surfaces: [], candidates: [<C ids>], question: Q1,
       dimension: VD1, title: "", evidence: "file:line|E or A id", evidence_kind: static|observed, current_behavior: "",
       ideal_behavior: "", gap: "", compensating_controls_considered: "",
       change_type: add|remove|relocate|tune|upgrade|replace|rescope|enforce|unify|persist|clarify|retune_gate,
       proposed_change: "", acceptance: "", severity: critical|high|medium|low, severity_rationale: "",
       confidence: CONFIRMED|HYPOTHESIS,
       roadmap_crossref: {classification: novel|planned-insufficient|planned-unbuilt, item_ids: [],
                          dedup_search_terms: [], dedup_hit_count: 0, note: ""},
       effort: XS|S|M|L, after_rds_move: holds|changes|falls_away|unknown, depends_on: [<finding ids>],
       sequencing: {safe_to_queue_now: true, blocked_behind: [], note: ""}}
  rejected_candidates:
    - {candidate: "", why_dismissed: "", compensating_control: "", control_property_match: "", decision_or_item_id: ""}
  summary: {total_findings: 0, novel_count: 0, planned_insufficient_count: 0, planned_unbuilt_count: 0,
            top_improvements: [<finding ids>], highest_leverage_change: <finding id>, top_opportunities: [<OPT ids>],
            rust_component_answer: "", rust_everything_answer: "", nearest_tipping_point: <part or null>,
            maturity_S1: "", maturity_S2: "", maturity_S3: "", maturity_S4: "", maturity_S5: "", maturity_S6: ""}
```

Rules, binding:
- COUNTING INVARIANT: `findings[]` is the SOLE enumerated list of defects. `total_findings = len(findings) = novel_count +
  planned_insufficient_count + planned_unbuilt_count`. Rejected candidates live in `rejected_candidates`, NOT in findings.
  Every other block is a system of record, referenced from findings and never counted as one. `top_improvements` (at most 5)
  and `highest_leverage_change` MUST be finding ids; with no findings write `[]` and `null`. `top_opportunities` (at most 5)
  MUST be inventory ids, ordered by objective O1 to O5 and, within one objective, by which you judge helps
  most, at most one per `alternative_group`.
- `surface: shared` needs a non-empty `affected_surfaces`; otherwise `affected_surfaces` is `[]`. `question` and `dimension`
  hold the ONE question and ONE dimension the finding serves most.
- At most 25 inventory rows. Every finding whose change would improve O1-O5 has an inventory row pointing at it; if the
  cap binds, leave out rows that no finding, no candidate and no `fixes_assumed` names, lowest objective first.
  `recommended` is "yes" where you judge the saving worth the effort and the risk.
- Unit for `migration_cost`: `lines_to_replace` is non-blank non-comment lines counted with the command in A13;
  `test_files` is test files that mention the replaced modules, found as in A13; `contracts` is files under
  `docs/contracts/` that would change; `functions_reached` names every deployed function whose code or package would
  change.
- Scales. Effort: XS one small pull request, S one pull request with tests, M one plan of several pull requests or an
  infrastructure apply, L several plans, a migration or a new Decision. Risk: low, a revert undoes it and no data, layout or
  auth is touched; medium, it touches the request path or infrastructure and can be rolled back; high, it touches data
  layout or the catalog, or is hard to reverse.
- An estimate states its arithmetic and its E-rows. Where you cannot estimate, write `null`, say why, and set HYPOTHESIS. No
  row saves more than the cost it removes.
- Write yes and no in quotes ("yes"), so that they stay text. A value shown as "" takes text or a number, as fits.
- `after_rds_move`: `holds` (the same afterwards), `changes` (its size or its fix differs; say how in the row's text),
  `falls_away` (the move removes it, so nothing should be built for it now), `unknown`.
- `evidence_kind`: `static` rests on repository text you read; `observed` rests on an E-row.
- CONFIRMED needs the mechanism traced to file:line by you AND, for any quantity, an E-row that shows it. A quantity that
  rests on [lab] rows alone is HYPOTHESIS when stated as a production figure, and may be CONFIRMED when stated as a ratio,
  except in `attribution`, where a [lab] layer is always HYPOTHESIS.
- `control_property_match` is REQUIRED whenever a compensating control is the reason for a dismissal: name the property the
  control exercises, cite where it operates, and say why it would FAIL if the defect were real.
- Under a true `meta` flag, the report's Intake section names the flag and what it weakens.

Write `audits/telemetry-read-write-<sha>.md` with exactly these eight `## ` sections in this order. The cap of 1500 words
covers everything after Intake except table rows (lines that start with `|`), counted with `wc -w`. Write it for the
operator: plain words, no internal codes without a short explanation.
1. `## Intake`: audited commit, model, true meta flags, web lookups used, stale anchors, contract notes.
2. `## The short answer`: at most 120 words. What to do first, what to leave alone, and when a Rust rewrite would be
   justified, for one component and for everything, on cost first, with the monthly saving today beside the cost of making it.
3. `## Where time and memory go`: one short table, one row per surface S1-S5.
4. `## Findings`: a table of every finding (id, severity, title), most severe first; then, not counted as findings, one
   line for each defect marked `covered`: what fails, its owner, and whether the fix is in the audited tree (its
   `rejected_candidates` row says so in `why_dismissed`).
5. `## What to improve`: at most 12 inventory rows with `recommended: yes`, ordered by objective O1 to O5: change, saving,
   effort, monthly cost, risk, owner.
6. `## Keep, upgrade or replace`: a table of the eight parts with verdict, what it costs to run now, the most replacing it
   could save a month, and the reason in one line.
7. `## Tipping points`: a table of the ten rows: alternative, tipping multiple, band, saving today and saving needed a month,
   multiple on waiting time, when at present growth, what to watch.
8. `## Open points`: the Q8 answers the operator most needs, and the measurements that would settle what is undetermined.
Nothing appears in the report that is not in the YAML.

## 15. SEVERITY + MATURITY

Severity applies to findings only. Assign it AFTER judgment, by defect class, never inherited from this prompt's framing
or from a rec's priority, and for the system as it stands, before any fix:
- critical: telemetry can be lost, or a wrong answer trusted, without anyone being told; or a read or write that agents or
  gates depend on fails every time at today's volume with no way round it.
- high: a read, a write or a piece of upkeep fails in some or all cases at today's volume, or would at 3x; or such a failure
  goes unreported; AND the compensating controls you considered are insufficient. Where they are sufficient: medium.
- medium: a read, write or upkeep job would fail at 10x, or within six months at today's daily volume; or a dependency leaves
  support with no adequate plan to move; or settings that cause no failure now would cause one after an ordinary change
  elsewhere.
- low: a failure expected only beyond that; or a record that would not explain a failure, where no failure is hidden.

Compensating controls must PROPERTY-MATCH: the control exercises the same property AND would fail if the defect were real.
Apply the counterfactual to the control. One that cannot catch the break neither lowers severity nor justifies dismissal.

Maturity, computed LAST, per surface, top-down, first match wins. A finding counts against its `surface`, or, when that is
`shared`, against every surface in `affected_surfaces`.
- frontier = 0 critical or high findings AND the surface is in no `missed_on` list of an `external_checklist` row that
  counts.
- strong = 0 critical AND at most 1 high.
- solid = at most 1 critical.
- nascent = otherwise.
A surface with a defect marked `covered` whose fix is not in the audited tree can be neither frontier nor strong.
The top tier stays reachable where you argued a property-matched control; this prompt's framing does not foreclose it.

## 16. COMMIT / PR MECHANICS

1. You are on `audit/telemetry-read-write-<sha>`, created from the audited base in Section 5 step 1. This is a deliberate
   exception to the harness-assigned session branch: `docs/contracts/git-ops.yaml` registers `audit/` as an extra push
   destination, and the audit needs a clean two-file diff.
2. Pre-push gate: the YAML parses (`bin/venv-python -c "import yaml,sys; yaml.safe_load(open(sys.argv[1]))"
   audits/telemetry-read-write-<sha>.yaml`); the counting invariant holds; the fixed-length blocks have their pinned
   number of rows (C 19, failures 7, demand 8, design_fit 7, replacement 8, tipping_points 10, EC 12, question_answers 8,
   per_surface_assessment 6, rubric_ratings 42); the report is within its cap; and neither file contains an AWS account
   id, an ARN, an API id, or an API or Function URL. `bin/venv-python -m scripts.validate --pre` is OPTIONAL here
   (advisory outside CI); an unrelated failure goes in `meta.contract_notes` and is never fixed.
3. `git add` exactly the two files, then `git commit -m "audit: telemetry reads and writes"` (plus any attribution trailer
   your harness instructs) with the session's configured identity and signing. If a pre-commit hook rejects the commit,
   fix the cause inside your two files; never bypass the hook. IF the cause lies outside them, or the commit fails for
   another reason such as signing: make no commit and end the turn with a message naming the file paths and the output.
4. `git push -u origin HEAD` as a tool call on its own. On a network error retry up to 4 times. IF it still fails: end the
   turn with a message naming the branch, the commit, the error and the `summary:` block.
5. Open one pull request, ready for review and NOT draft, base `main`, title `audit: telemetry reads and writes`, body = a
   2-3 sentence lede plus the `summary:` block in a yaml fence, plus any footer your harness instructs. Use
   `mcp__github__create_pull_request` (owner `otl-labs`, repo `ontheloop`); IF that tool is absent, use
   `gh api -X POST repos/otl-labs/ontheloop/pulls` with the same fields. IF both fail: end the turn with a message naming the
   branch, the commit, the error and the intended title and body.
6. END THE TURN. Do not poll, do not merge, do not subscribe, do not approve. The human disposes of the pull request.

## 17. GUARDRAILS

- Write boundary (closed list): the ONLY repository files you create or modify are `audits/telemetry-read-write-<sha>.yaml`
  and `audits/telemetry-read-write-<sha>.md`. You do NOT edit code, Terraform, the roadmap, Decisions, contracts, skills or
  workflows; do NOT file or update a recommendation; do NOT deploy, apply, dispatch a workflow or change any setting.
- No call to the telemetry writer or either telemetry reader, no CloudWatch query, no benchmark (Section 5).
- This repository is public. Never write an account id, ARN, API id, URL of the API or a function, credential, or any
  transcript text into either file or the pull request. Function names, metric names and the figures in Section 10 are fine.
- Precision over volume. Fewer than about 6 surviving findings is a valid result: state it plainly; do not pad. Do not
  manufacture a finding to carry an opportunity.
- A run that merely restates the candidates has failed. So has a Q5 or Q6 that ends in "keep" or "rewrite" without the
  arithmetic that got there.
- If an anchor does not resolve, record it and downgrade what rested on it to HYPOTHESIS. Never invent, never abort.
