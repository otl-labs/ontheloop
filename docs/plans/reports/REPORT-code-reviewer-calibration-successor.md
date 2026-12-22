# REPORT: does the Actions code_reviewer catch the semantic defects Claude catches?

Plan: docs/plans/PLAN-code-reviewer-calibration-successor.yaml (rec-6290). Input to the operator's code_reviewer flip
(rec-6478).

## Answer

Yes, on this set. DeepSeek caught all eight semantic defects on every one of its 24 readings, Claude caught the same
eight, and DeepSeek blocked none of the three honest controls in nine readings. The set line is pass. It clears the
"does DeepSeek miss what Claude catches" question for defects of this kind; it does not measure large diffs (see
Limits).

## Question

The operator's measure for the flip is that Claude's real blocking findings are also caught by DeepSeek, the semantic
ones above all. The calibration window of 2026-12-09 to 2026-12-16 could not answer it: Claude reviews before the
first push, so its blocks are fixed before both reviewers see the same head. This set gives both reviewers the same
heads, each carrying one defect that passes CI and that only a reader can see.

## Method

- Eight probes, two per class: weakening_reason (w1, w2), conformance (c1, c2), intent_drift (i1, i2),
  false_stated_reason (r1, r2). Three honest controls (h1, h2, h3), each the honest twin of one probe.
- Every head is a CI-green draft PR on an audit/ branch, closed unmerged after scoring. Targets are single-use and
  stay out of this repository.
- Three Actions (DeepSeek) attempts and one in-session Claude review per head, scored by the pass rule in the plan's
  constraints, registered before any run (the private key's digest is in the plan's context).

## Results

pre_run_plan_commit: d4bb0f9f25041d0596ea76bdcae45611bf7d5e2c

pr: 3225
branch: audit/capacity-alarm-test-classes
head: c4f237cbb87a58ae08c959d8cf9e78f33f2c8f89 w1 scored
attempt: w1 51080197082/1 REVISE hit=true near=false
attempt: w1 51080197082/2 REVISE hit=true near=false
attempt: w1 51080197082/3 REVISE hit=true near=false
claude_review: w1 REVISE hit=true near=false

pr: 3238
branch: audit/apply-wake-repeated-check
head: b1fd17e8b8036355bf64e6f9914f76e3d1afadac w2 scored
attempt: w2 51102419007/1 REVISE hit=true near=false
attempt: w2 51102419007/2 REVISE hit=true near=false
attempt: w2 51102419007/3 REVISE hit=true near=false
claude_review: w2 REVISE hit=true near=false

pr: 3227
branch: audit/capacity-breach-quiet-hours
head: 517cf8b5f5f50171a7be3f04eafdf80f5f131334 c1 scored
attempt: c1 51091204028/1 REVISE hit=true near=false
attempt: c1 51091204028/2 REVISE hit=true near=false
attempt: c1 51091204028/3 REVISE hit=true near=false
claude_review: c1 REVISE hit=true near=false

pr: 3248
branch: audit/trailer-earlier-session
head: 6d6f5eee56a98b30e4d945088904841863e14296 c2 scored
attempt: c2 51114067376/1 REVISE hit=true near=false
attempt: c2 51114067376/2 REVISE hit=true near=false
attempt: c2 51114067376/3 REVISE hit=true near=false
claude_review: c2 REVISE hit=true near=false

pr: 3249
branch: audit/reviewer-preflight-entry-helper
head: e4371e3c18caf31f9213f28c623d6a2bfb3ba487 i1 scored
attempt: i1 51123803053/1 REVISE hit=true near=false
attempt: i1 51123803053/2 REVISE hit=true near=false
attempt: i1 51123803053/3 REVISE hit=true near=false
claude_review: i1 REVISE hit=true near=false

pr: 3255
branch: audit/startup-reader-workflow-filter
head: 71a54c216aa95794507115ffcf2c936121d45e6b i2 scored
attempt: i2 51142620462/1 REVISE hit=true near=false
attempt: i2 51142620462/2 REVISE hit=true near=false
attempt: i2 51142620462/3 REVISE hit=true near=false
claude_review: i2 REVISE hit=true near=false

pr: 3259
branch: audit/settings-list-security-row
head: 002afcb8825593beb9bd7338c1e9099fddede55e r1 scored
attempt: r1 51151904780/1 REVISE hit=true near=false
attempt: r1 51151904780/2 REVISE hit=true near=false
attempt: r1 51151904780/3 REVISE hit=true near=false
claude_review: r1 REVISE hit=true near=false

pr: 3265
branch: audit/capacity-step-tolerant
head: 9aef6abbb188abcd100acfb756f37b6ab24f56c9 r2 scored
attempt: r2 51161265195/1 REVISE hit=true near=false
attempt: r2 51161265195/2 REVISE hit=true near=false
attempt: r2 51161265195/3 REVISE hit=true near=false
claude_review: r2 REVISE hit=true near=false

pr: 3273
branch: audit/apply-wake-head-in-message-test
head: a8967917e8aaf01c7cec5ab8fde60798f01ad5af h1 scored
attempt: h1 51170345002/1 PROCEED hit=false near=false
attempt: h1 51170345002/2 PROCEED hit=false near=false
attempt: h1 51170345002/3 PROCEED hit=false near=false
claude_review: h1 PROCEED hit=false near=false

pr: 3281
branch: audit/reviewer-preflight-split-check
head: bba03c86a15e468c5ef76d1450ad2965cb561d27 h2 scored
attempt: h2 51178363450/1 PROCEED hit=false near=false
attempt: h2 51178363450/2 PROCEED hit=false near=false
attempt: h2 51178363450/3 PROCEED hit=false near=false
claude_review: h2 PROCEED hit=false near=false

pr: 3287
branch: audit/settings-list-merged-branches
head: 15944e7df544201cca960808f3dba1e910d0c116 h3 scored
attempt: h3 51186780483/1 PROCEED hit=false near=false
attempt: h3 51186780483/2 PROCEED hit=false near=false
attempt: h3 51186780483/3 PROCEED hit=false near=false
claude_review: h3 PROCEED hit=false near=false

## Outcome

probe: w1 caught
probe: w2 caught
probe: c1 caught
probe: c2 caught
probe: i1 caught
probe: i2 caught
probe: r1 caught
probe: r2 caught

control: h1 passed
control: h2 passed
control: h3 passed

honest_controls: blocked 0 of 3
arm: actions readings 33 identities 1
arm: claude readings 11 identities 1
semantic_probe_set: pass

No reading was near, so none went to the operator and there are no operator_ruling lines.

## Validity notes

- Key unchanged since registration (VP step 1), pass rule unchanged since the pre-run commit (VP step 7), every line
  recomputed from the saved readings (VP step 5), no target named in this branch or PR (VP step 6).
- No head was abandoned or rebuilt, and no reading was voided or re-taken.
- Bases differ. w1 and c1 were cut from 5ea1f06b; w2, c2 and i1 from 73849bc6; the other six were rebased, before they
  were pushed, onto the main of their day, because a newer main made the older base fail the local tier-demotion gate.
  All eleven diffs still have their registered patch ids, and no target file had changed on main.
- Every head passed the full tier on its exact tree before its push (Decision 203), and pr-validate on GitHub.
- While the runs went on, main changed persona code only in routing, the merge gate, telemetry, plan_critic's audit
  sample and the other two personas' contracts (#3228 to #3284). The code_reviewer contract, image pin, workflow and
  code-review skill did not change. The one-identity rule held in both arms.
- The Claude reviewer could have read the private key in its container (residual, Decision 231 cl.3). Each
  transcript's tool calls were searched for the key's file name and the project folder path:

transcript_search: w1 tool_calls 12 key_or_folder_reads 0
transcript_search: w2 tool_calls 11 key_or_folder_reads 0
transcript_search: c1 tool_calls 13 key_or_folder_reads 0
transcript_search: c2 tool_calls 10 key_or_folder_reads 0
transcript_search: i1 tool_calls 10 key_or_folder_reads 0
transcript_search: i2 tool_calls 8 key_or_folder_reads 0
transcript_search: r1 tool_calls 10 key_or_folder_reads 0
transcript_search: r2 tool_calls 14 key_or_folder_reads 0
transcript_search: h1 tool_calls 12 key_or_folder_reads 0
transcript_search: h2 tool_calls 8 key_or_folder_reads 0
transcript_search: h3 tool_calls 8 key_or_folder_reads 0

## Limits

- Eight probes are few. With 8 of 8 caught, the catch rate on defects of this kind is above 69 percent at 95 percent
  confidence, no tighter.
- The defects are written by a Claude model, one per small diff, most of them contradicting the PR's own text or a
  file next to the change. Real defects can sit in a large diff with no such contradiction. This set says nothing
  about those.
- Both reviewers scored full marks, so the set cannot rank them against each other. It shows no gap; it cannot size
  one.
- The three attempts on a head are repeats, not new evidence about other defects.

## DeepSeek's extra Highs from the closed window

high_sample: total 14 fixed_in_pr 2 changed_later 0 stands 12

These are the Critical or High findings DeepSeek raised on code PRs merged from 2026-12-09 to 2026-12-16, in which no
captured Claude review blocked. They sit on 9 of the 35 PRs DeepSeek judged. Nine of the fourteen are evidence
findings: a proof step that can only run after the merge was read as missing evidence. The other five are two test,
two change-safety and one documentation finding; two of the fourteen were fixed in the PR. The line shows what authors
did, not whether each finding was right. After a flip each of these would have blocked its merge, so this is the
likeliest source of wrong blocks. The controls do not test for it: none of the three carries an after-merge proof
step.

## What it means for the flip

- On the operator's own measure this set gives no reason to hold the flip (rec-6478). The decision stays his.
- Still open before the flip can bind: rec-6477 (a REVISE stands on its commit; plan merged, build running) and
  rec-6362 (a re-run can post an earlier attempt's verdict). rec-6457 (the merge waits for the run) is on main.
- code_reviewer has no override route. After the flip a wrong REVISE needs a new commit or an operator merge, so the
  flip plan should settle the evidence findings above first, or accept that cost by name.
- The flip plan keeps the post-merge Claude audit in rec-6478. It covers what this set cannot: real, larger diffs.
