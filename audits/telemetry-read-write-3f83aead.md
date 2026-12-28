# Audit: telemetry reads and writes

Companion record: `audits/telemetry-read-write-3f83aead.yaml`. Finding ids (TRW-nn) and improvement ids (OPT-nn) are
that record's. E-numbers are the measurements the audit was given; "lab" figures support ratios, not production times.

## Intake

- Audited commit: `3f83aead` (main, 2026-12-22). Measurements were taken at `b15eff2b`.
- Model: not recorded here; the session harness forbids model identifiers in repository artifacts.
- Flags: none true (`degraded_dedup` false, `web_unavailable` false). Web lookups used: 11 of 12. Rec searches and
  reads: 24 of 30.
- Stale anchors: two. The structured reader's handler changed after the anchors were read: an out-of-memory read now
  closes the warm connection (commit 53095abc), so the measured knock-on failures are the "before". The structured
  reader is 1,657 lines, not 1,653.
- Contract notes: the two AWS price pages showed US East list prices only; lab-to-production factor 2.5 where used;
  pricing follows the given yardstick (one planned change = 50 USD). Whether commit 53095abc is deployed was not checked.

## The short answer

Do first: repair the transcript reader in one operator deploy (its whole-session read fails every time and it is not
reset after an out-of-memory error); add alarms for failures on the route agents use and for a cleanup that does not
finish; give the arrival check a narrow verb; change the write statement's form; start the engine upgrade, due before
2027-03-01. Leave alone: Python, DuckDB, the Parquet store and Lambda. Rust is not justified on cost at any volume
covered: one component saves at most 0.06 USD a month against 66-137 USD to make plus 50 a year (160-780 times today's
volume); everything saves 0.10-0.20 against 1,512-8,172 plus 100 a year (670-6,900 times).

## Where time and memory go

| Surface | Where the time is | What sets peak memory |
|---|---|---|
| Capture (final pass, 4.5 MB transcript, lab) | All in the client: 0.39 s, half of it masking, two parses; plus 0.13-0.17 s start-up | Parsed objects: 74 MB, 16 times the file |
| Write path (200 rows) | Open connection: one parameter per cell about 75 percent, planning 15, checks 5. New connection: connecting 95 percent | Not recorded; 316 MB before any request |
| Structured reader (one-day window read) | Open connection: the engine 98 percent, Python 2. New connection: connecting 73 percent (11.5 of 15.7 s) | The engine at its 300 MB limit on a 300 MB process floor |
| Transcript reader (one page of a 1 MB row) | Masking 30-57 percent, row lookup 20-60, object fetch not measured | Not measured |
| Upkeep | Merge pass: connecting a third to a half, rest not timed apart. Cleanup: the closing read check, where every attempt ended | The closing check: about 1,770 MB against 1,536 MB |

Running cost today, USD a month: functions 6.80, monitoring about 5.20, catalog about 20 (shared, paid either way), CI
0 (about 33 if billed). A caller also waits 0.7 to 1.2 s per call outside any function.

## Findings

| Id | Severity | Finding |
|---|---|---|
| TRW-01 | high | Session-level transcript reads carry text through window operators and run out of engine memory today |
| TRW-02 | high | The transcript reader keeps its connection after an out-of-memory error (one worker, no reset) |
| TRW-03 | high | A handled 5xx or refused call on the route agents use raises no alarm on any telemetry function |
| TRW-04 | high | A cleanup that crashes or times out tells nobody; its liveness alarm reads a step before the one that fails |
| TRW-06 | high | A session-end capture pass that stops is not retried and leaves no record outside the container |
| TRW-05 | medium | The cleanup's closing check reads all history every pass against a 900 s ceiling |
| TRW-07 | medium | The pinned engine leaves support on 2027-03-01; the move reaches nine functions and has not started |
| TRW-08 | medium | Engine memory limits are literals unrelated to function memory; writer and maintenance set none |
| TRW-09 | low | The structured reader's log names no verb, caller or rows |

Nine findings: one new (TRW-06), four owned by a rec whose stated acceptance would not remove the defect, four owned and
not started. Already covered, not counted:

- A structured-reader worker kept failing after one out-of-memory read: rec-6543; the fix is in the audited tree.
- The persona listing runs out of memory beyond one day and exceeds 6 MB: rec-6537 and rec-6518; plan merged, fix not
  in the tree.
- The weekly cleanup runs out of memory in its closing check: rec-6555; plan merged, fix not in the tree.

## What to improve

Twelve of the 22 recommended rows, by objective (O1 failures, O3 CI and agent time, O5 cost). Three more are already in
progress (OPT-03, OPT-04, OPT-05).

| Change | Saving | Effort | USD a month | Risk | Owner |
|---|---|---|---|---|---|
| O1 OPT-01 Join transcript text after ordering and paging | Whole-session reads and one slice in six stop failing | M | 0 | medium | rec-6463, not started |
| O1 OPT-02 Reset the transcript reader after out-of-memory | One failed read no longer fails the next | XS | 0 | medium | rec-6557, not started |
| O1 OPT-06 Alarm on maintenance errors; completion metric; no automatic re-run | A failed cleanup known the same day | S | 0.3 | low | rec-3908, not started |
| O1 OPT-09 Alarm on 5xx and refused calls on every route | Failures reported wherever they happen | S | 1.5 | low | rec-5185, T1.9, not started |
| O1 OPT-07 Record the closing check's seconds and spread its read | The check stops failing by time | M | 0.2 | medium | rec-6555 in progress, does not cover it |
| O1 OPT-10 Retry and count a stopped final capture pass | A session's tail retried once, loss countable | S | 0 | low | none |
| O1 OPT-11 Move to DuckDB 2.0.x after a rehearsal on a clone | Support to 2027-10-22; list-building reads fit | M | 0 | high | rec-4810, not started |
| O1 OPT-12 Derive engine limits from function memory; readers at one vCPU | About three times the memory for week-long reads | S | 0.8 | medium | rec-4493, rec-4492, not started, in part |
| O3 OPT-16 Presence verb for the arrival check | About 9,900 of 10,948 reader seconds a week | M | 0 | medium | none |
| O3 OPT-14 One JSON document parameter in the write statement | 2,600-3,000 of 6,291 s a week; warm p95 under 2,000 ms | S | 0 | medium | rec-5291 in part |
| O3 OPT-17 Ask the writer for its capabilities once per session | About 6,000 of 7,590 calls a week | S | 0 | medium | rec-5188, not started |
| O5 OPT-23 Keep one environment warm per function | Up to 0.8-1.0 USD a month and most 16 s first calls | XS | 0.05 | low | rec-5042 in part |

## Keep, upgrade or replace

| Part | Verdict | Costs now, USD a month | Most replacing could save | Reason |
|---|---|---|---|---|
| Language: masking | keep and tune | 0.11 | 0.02 | Masking is repeated per page and per search; a cache removes more than a native engine's 2.15 times |
| Language: transcript parsing | keep and tune | 0 | 0 | No cloud cost and nobody waits; parse once per pass first |
| Language: row checking | keep and tune | 0.25 | 0.02 | The large share is the statement's form, removed in the engine |
| Language: request handling | keep and tune | 0.09 | 0.04 | Python is 2 percent of a read |
| Engine version | upgrade | 0 | 0.5 | Support ends 2027-03-01; 2.0 also passes the reads that fail on memory |
| Engine | keep | 6.8 | 0.3 | No measured gain elsewhere; the strongest competitor (DataFusion) is pre-1.0 for this format |
| Table format and store | keep and tune | 4.0 | 3.0, shrinking | Rows in PostgreSQL cost more to store as history grows; unmeasured for window reads |
| Compute | keep and tune | 6.8 | 0 | A service costs more than Lambda below about 26 times today's volume |

## Tipping points

Multiples of today's volume. "Needed" is the monthly saving that repays making it within a year plus a year's upkeep.

| Part: alternative | Tipping multiple | Band | Saving today / needed, USD a month | Waiting multiple | At present growth | Watch |
|---|---|---|---|---|---|---|
| Masking: native module | 160-780 | beyond 10x | 0.02-0.06 / 9.6-15.6 | 5-18 | - | Masking time per call (not recorded) |
| Transcript parsing: compiled capture client | 29-60 (transcript size) | beyond 10x | 0 / 65-324 | none | - | Transcript size per pass (not recorded) |
| Row checking: native module | 740-3,400 | beyond 10x | 0.01-0.02 / 13.5-37.3 | none | - | Seconds outside the write transaction |
| Request handling: native encoder | 220-560 | beyond 10x | 0.02-0.04 / 8.8-11.1 | 5-10 | - | Encoding time per call (not recorded) |
| Engine version: DuckDB 2.0.x | 4-10 | within 10x | 0.3-0.5 / 4.2-12.5 | 1.5-3 | About 4 months at the rise in commits; never at a flat volume | Days to end of support |
| Engine: DataFusion | none | not volume-driven | 0.1-0.3 / 33 | none | - | Connect time by step (not recorded) |
| Store: rows in PostgreSQL | 11-34 | beyond 10x | 1.5-3.0 falling to zero / 37.5 | 1.3-2 | - | Warm write p95; completed cleanups |
| Compute: long-running service | 26-30 | beyond 10x | -6 to -34 / 12.5 | 2.3-3.6 | - | New-environment calls a week |
| Stored results for closed days | 11-34 | beyond 10x | 0.05-0.16 / 20.8 | 1.2-2 | - | Share of reads over closed days (not recorded) |
| Everything in one compiled language | 670-6,900 | beyond 10x | 0.1-0.2 / 134-689 | 3-10 | - | Python's share per function (not recorded) |

No price of making changes a language band: the yearly upkeep alone is more than ten times the saving. Where the
waiting multiple is low (stored results, a row store, the engine move), the case could be made on waiting at one to two
times today's volume if an hour a week is worth more than the "needed" figure; those figures assume every measured
read second is waited for and have no production measurement behind them.

## Open points

- One week of work: the transcript reader deploy (TRW-01, TRW-02), the two alarm changes (TRW-03, TRW-04), the arrival
  verb (OPT-16), the write statement (OPT-14), the per-call log line, and the start of the engine rehearsal.
- The single most useful measurement: one log line per call on both readers with the verb, the caller, rows, and the
  milliseconds spent connecting, in the statement, in masking and in encoding (OPT-13).
- The catalog move to RDS changes no measured phase and no tipping point. It creates the instance on which a row store
  could be measured, and lets the readers' worker limits be re-derived.
- A recorded reversal trigger for the write shape may already be met unread: the catalog statistics-row ceiling
  (3,571,388) against about 3.9 million implied by today's commit rate.
- The warm-write budget of 2,000 ms is passed at p95 (2,433 ms); its cause is the statement's form, which neither Neon
  tuning nor RDS changes.
- Nothing ever leaves these tables. Storage is cheap; what an age limit would relieve is the cleanup's closing read.
  Deciding it reopens Decision 192 clause 3a, and Decisions 199 and 84 if text is dropped or archived.
- An existing trace store would cost several times this system at today's volume and reopen at least nine Decisions.
- Most likely to mislead: the cost table (failures and waiting do not show in dollars), compiled-language ratios on
  loops that hold cents, and lab times read as production times.
- Unsettled until measured: how often a final capture pass stops; the bounded closing check's duration; masking's and
  Python's real shares; rows in PostgreSQL; a long-running service.
