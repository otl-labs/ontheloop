# Work-item system build plan -- audit at 7177bcf1

Data: `audits/work-item-system-build-plan-7177bcf1.yaml`. This page is the executive layer; the YAML is the record.

## Synopsis

Build it, but as a slice before the MVP and the rest after. The loop's first iteration is defined on a recommendation, so
nothing forces roadmap items into the store early; what does argue for starting is that the queue item on the critical
path (T4.3) would otherwise be built against a table the design replaces. The first slice is: one Decision that
re-decides the sequencing, the three core tables filled in shadow from the rec log and proven by a reconciliation
receipt, the two admission fields re-derived, and the pick surface. The priority queue becomes a view: a deterministic
"what can start now" read, plus an append-only table of ranking judgments that the view reads as one ordering key. The
rec log stays the system of record until after the MVP, and the roadmap stays in git, projected into the store at merge.
The whole backlog migrates; nothing is bulk-closed. Before the start gate opens the operator has three decisions:
dispose of the pilot fixture (CD.45) by 2027-01-31; hold T4.3 so no workspace builds it as written; and, only if the
governing Decision has not merged by 2027-03-29, record a Decision 197 review outcome (PG-01 to PG-03).

## Verdicts

| Q | Question | Verdict |
|---|---|---|
| Q1 | Is the design still current? | needs-re-decision: 11 of 13 clauses hold; the sequencing clause and the edge grain do not |
| Q2 | Still best practice? | partial: sound model, silent on migration method and forge interoperability |
| Q3 | Prerequisites | ready-after-named-prerequisites: none is undeliverable |
| Q4 | How much, when | staged-slice-now |
| Q5 | Priority queue | hybrid-view-plus-ranking-events; T4.3 rescoped onto work items |
| Q6 | Migration | strangler-dual-read: both stores live, receipt before every switch |
| Q7 | Stale fields | partial: every field has a route; four move to an extension block |
| Q8 | Build sequence | sequence-ready-with-open-forks: 7 phases, 38 plans, 16 before the MVP |
| Q9 | Coordinator template | fit-with-adaptations, none to a gated key |

## What the evidence showed

- Recomputing `risk` and `automatable` for 15 recs reproduced every stored value, and showed why they are stale: the
  coverage file the formula reads does not exist, so for any non-code file risk is decided by effort alone, and a file
  that is missing scores like one that exists. `automatable` can only be true for the smallest items; 2,307 of 2,543
  open recs read false.
- The queue table has no rows, no column for the reasons its own reader displays, and its producer prompt still names
  the deleted executor's commands.
- Mapping 15 recs and 10 tier items onto the target model found no field that needs a second table shape.
- Across the 10 latest built plans, recording only the merge trailer would lose a follow-on link in 3 and a criterion
  link in 1; the merged plan carries all of them as typed fields.
- The verb rename touches at least 636 files, but 447 are historical plan files that should never be rewritten.
- 22 of 40 code readers of the roadmap open the file directly, including verdict personas and PR checks that run with
  no warehouse credentials.

## Build sequence

1. PH1 Governance and design closure (pre-MVP). Exit: the new Decision is merged, the roadmap has a live item for the
   slice, the edge, core-table and queue contracts pass their checks, and the coordinator contract carries the
   cross-workspace rules in use.
2. PH2 Task-kind core in shadow (pre-MVP). Exit: the receipt shows zero mismatches across every rec on the agreed number
   of consecutive runs, and a second backfill writes nothing.
3. PH3 Pick surface (pre-MVP). Exit: T4.3's rescoped criteria are met, preflight shows the frontier, the old queue table
   is gone from the registry.
4. PH4 Task-kind authority flip and verb rename (post-MVP). Exit: a clean receipt taken after the last direct rec-log
   write, and the programme's own recs read back from the new store.
5. PH5 Epic-kind projection and reader cutover (post-MVP). Exit: the roadmap's eligible set equals the store's on the
   agreed runs; `/orient` and preflight read the store.
6. PH6 Graph completeness (post-MVP): evidence, notes, ownership events, merge-authored edges. Exit: the matching T4.23
   criteria are met and the three ownership recs (rec-5713 to rec-5715) are closed.
7. PH7 Local adapter, alias removal, optional epic authority flip (post-MVP). Exit: the port has a local adapter as its
   oracle and the old verb names are gone.

Budget estimate: 38 plans, about 88 worker sessions, about 24 calendar weeks (roughly 9 before the MVP). Operator load
peaks in PH1 at about three approvals and two or three real forks a week. Checkpoints after PH1 and PH3. Stop rule: two
consecutive red receipts pause every cutover; a critical-path item waiting on this programme pauses all of it.

## Prerequisites that block the start

- The start gate: the three verdict-persona items (T4.28, T4.29, T4.30) complete. All three are not started with 19
  criteria open; this audit estimates mid-February to end of March 2027 (inferred).
- A Decision amending Decision 197's sequencing clause and Decision 241's "build post-MVP" line (plan WP-01).
- A live roadmap item for the slice; T4.23 (the deferred item that today holds the whole model under a local-adapter
  title) retitled and split; T4.3 rescoped (WP-02).
- The edge grain settled. A plan the operator approved in October changes it, was never built, and drafted a Decision
  number now used by another Decision (WP-03).
- Contracts and data-model consults for the core tables (WP-04) and the queue (WP-05).
- A home for new verb code: the two modules every verb would touch are within about ten lines of the 500-line limit
  (WP-07).
- The coordinator contract adapted and its harness facts re-verified (WP-06).
- Before the gate, from the operator: the pilot fixture decision (PG-01, due 2027-01-31) and the hold on T4.3 (PG-02).

## Open forks

| Fork | Recommendation | Decided by |
|---|---|---|
| Edge grain: one row per edge, or per edge-state event | Edge-state events, as the already-approved plan proposes | operator |
| System of record for roadmap items | Stay git-authored and project at merge; decide any flip later, only with a generated export | operator |
| Where new mechanism code is born | Under `scripts/` with a release classification, moved later by the release work | advisor |
| How the shadow copy is written | Inside the writer, in the same write | advisor |
| History depth for migrated recs | Current version plus a pointer to retained history | advisor |
| Priority for roadmap items | Leave unset; order them by dependencies | planner |

## Top improvements

1. WIS-01 (high): rescope the queue item (T4.3) onto a derived frontier before anyone builds it as written.
2. WIS-02 (high): replace stored `risk` and `automatable` with a versioned derivation and an admission-time check.
3. WIS-07 (high): require a reconciliation receipt before any source is retired, and give every population a route,
   including the 97 archived items and their 386 criteria.
4. WIS-04 (high, highest leverage): the governing Decision and a live item; without them no pre-MVP plan has a home.
5. WIS-03 (high): settle the edge grain and finish or withdraw the stranded edge plan.
6. WIS-06 (high): name what replaces the roadmap's public, reviewed, credential-free read path before any reader moves.
7. WIS-10 (medium): put the cross-workspace conventions the workspaces already follow into the coordinator contract.

Fifteen findings in all: 3 novel, 10 owned but with an insufficient remedy, 2 owned and unbuilt. No critical finding.

## Coordinator kit

The YAML's `coordinator_kit` holds the filled goal, standing instructions (under 4 KB), memory seed, day-one steps,
eight workstreams and nine cross-workspace rules. The programme tracks itself on the old surfaces (tagged recs, plans in
git, a roadmap item) until its own authority flip, which reads the programme's open recs back from the new store.

## Degraded paths

None taken. Notes: one open CI red (rec-5906, a plan file missing a due-days field) was recorded and does not affect
this audit; five of twelve permitted web lookups were used; the shared coordinator log the prompt calls retired is open
and was still receiving notices on 2026-12-02, so it is treated as the live notice channel.
