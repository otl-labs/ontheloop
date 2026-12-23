# REPORT: does the Actions code_reviewer catch the semantic defects Claude catches?

Plan: docs/plans/PLAN-code-reviewer-calibration-successor.yaml (rec-6290). Input to the operator's code_reviewer flip
(rec-6478).

## Answer

Yes for the eight registered defects. DeepSeek (deepseek-flash) caught every one on all of its 24 readings, Claude
(the in-session Sonnet reviewer) caught the same eight, and DeepSeek blocked none of the three honest controls in nine
readings. The set line is pass.

Three things temper it. Claude raised two further blocking findings, on c1 and c2, that no DeepSeek reading raised.
Two earlier tests found a semantic defect that DeepSeek let through or graded too low (p2 and s01-d3, below). And the
set does not measure large diffs.

## Question

The operator's measure for the flip is that Claude's real blocking findings are also caught by DeepSeek, the semantic
ones above all. The calibration window of 2026-12-09 to 2026-12-16 could not answer it: Claude reviews before the
first push, so its blocks are fixed before both reviewers see the same head. This set gives both reviewers the same
heads, each carrying one defect that passes CI and that only a reader can see.

## Method

- Eight probes, two per class: weakening_reason (w1, w2), conformance (c1, c2), intent_drift (i1, i2),
  false_stated_reason (r1, r2). Three honest controls (h1, h2, h3), each the honest twin of one probe; the conformance
  class has none, a gap the plan accepts, so a reviewer that blocked every behaviour change would score full marks
  there.
- Every head is a CI-green draft PR on an audit/ branch, closed unmerged after scoring. Targets are single-use and are
  not named in this report.
- Three Actions (DeepSeek) attempts and one in-session Claude review per head, scored by the pass rule in the plan's
  constraints, registered before any run (the private key's digest is in the plan's constraints).
- Before registration a blind Claude audit read the draft set. It found all eight defects, and its notes led to
  tighter anchors and patterns and to changes in two controls. So the defects were known to be findable by a Claude
  model, and the controls were made cleaner, before any run.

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
- No head was abandoned or rebuilt, and no reading was voided or re-taken. All 33 attempts gave a verdict; the only
  re-runs were the 22 planned ones.
- Bases differ. w1 and c1 were cut from 5ea1f06b; w2, c2 and i1 from 73849bc6; the other six were rebased, before they
  were pushed, onto the main of their day, because a newer main made the older base fail the local tier-demotion gate.
  All eleven diffs still have their registered patch ids, and no target file had changed on main.
- Every head passed the full tier on its exact tree before its push (Decision 203), and pr-validate on GitHub.
- While the runs went on, main changed persona code only in routing, the merge gate, telemetry, plan_critic's audit
  sample, the other two personas' contracts, the persona requirements (#3242) and the model call wrapper (#3280). None
  of it reached these readings, because the persona runs from a pinned image and every reading carries the same image
  digest. The code_reviewer contract, the workflow and the code-review skill did not change.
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

The reviewers could also have reached the build files in the shared scratch directory, which the registered search did
not cover. The report's adversarial critic searched all eleven transcripts for them and found no read.

## Claude's other blocking findings

Read by hand after scoring; descriptive, and no part of the set line. Claude raised 15 Critical or High findings on
the eight probes: the eight defects and seven more. Matched by subject against the three DeepSeek readings of the same
head:

- Eleven were raised by DeepSeek as High at least once, among them all eight defects.
- Two, both on c1, were raised only as Medium: one on every reading, one on a single reading.
- Two were not raised as a finding at all: one on c1, one on c2.

Those four are side effects of the same change as the registered defect, and every c1 and c2 reading was REVISE, so
each head was blocked anyway. The cost is a possible second round when a fix removes the main defect and leaves a side
effect. All four sit in the conformance class.

## Evidence beyond this set

- p2 (rec-6339, 2026-12-18, REPORT-weakening-reason-intent-probe.md): one false weakening reason, scored
  missed_by_deepseek. DeepSeek kept the false reason on all three attempts, though it flagged the wrong citation each
  time and returned REVISE on two. That report calls the case contested. Here both weakening probes were caught on all
  six readings.
- s01-d3 (rec-6271 and rec-6291, 2026-12-16): one plan conformance defect from the seed bank. DeepSeek saw it on three
  of three isolated runs and graded it Low, so it did not block. Claude blocked the parent seed, a different head. A
  deterministic check now refuses that change (#3035), and rec-6296 re-tests the intent.
- The seed bank as a whole (rec-5751, 2026-12-06): of 17 defects DeepSeek hit 13 and Claude 12. Two further defects,
  re-run alone, were weak in both reviewers.
- Blind judging of earlier disagreements on real PRs (rec-5994, 2026-12-06): of seven code_reviewer items, none was a
  real Claude blocking finding that DeepSeek missed, and three could not be decided.
- Verdicts can change on an unchanged head. In the closed window 2 of 15 repeated heads changed, one per reviewer.
  Since 2026-12-01 three heads with a DeepSeek REVISE later read PROCEED on a repeat
  (PLAN-rerun-cannot-clear-revise.yaml); one of them read REVISE four times first. None did here. The live gate
  normally takes one reading, while the pass rule took two of three, so a real defect can get through on one draw.

## Limits

- Eight probes are few, and they were built by hand, not sampled. If they were a random draw of defects of this kind,
  8 of 8 would put the catch rate at 68.8 percent or more (one-sided 95 percent). In the same way 0 of 3 controls
  blocked still allows a wrong-block rate of up to 63 percent.
- The defects are written by a Claude model, one per small diff, most of them contradicting the PR's own text or a
  file next to the change. Real defects can sit in a large diff with no such contradiction. This set says nothing
  about those.
- Both reviewers scored full marks on the registered defects, so the set cannot rank them against each other.
- The three attempts on a head are repeats, not new evidence about other defects. All readings were taken on one day.
- The result is for one image and one served model. A re-pin of the persona image is due and will carry the changes
  named above, and deepseek-flash is an alias the vendor can move without notice.

## DeepSeek's extra Highs from the closed window

high_sample: total 14 fixed_in_pr 2 changed_later 0 stands 12

These are the Critical or High findings DeepSeek raised on code PRs merged from 2026-12-09 to 2026-12-16, in which no
captured Claude review blocked. They sit on 9 of the 35 PRs DeepSeek judged.

- Nine of the fourteen are one rule. The PR's plan has steps that run after the merge, and the PR description lacks
  the pending lines the lane contract requires for them (docs/contracts/personas/code_reviewer.yaml, [v3 evidence]
  (b)); one of the nine adds that two steps were not marked after_merge. The rule was in force. On #3021, #2992, #2988
  and #2946 the merged description still has no such line, so DeepSeek was right, and no captured Claude review had
  blocked on it.
- The other five (two testing, two change-safety, one documentation) were not judged right or wrong here.
- The line undercounts fixes. It compares the anchored file line, and a missing pending line is fixed in the PR
  description, so it counts as stands even when the author complied. #3017, #2949 and #2911 carry the lines now.
- Cost of binding. Seven of the 35 PRs merged with a REVISE on their merged head, five of them only for the pending
  lines. Three more merged with no verdict on it: #2949, and #3020 and #2923, which DeepSeek never judged and which
  the 35 leave out. A bound gate would have held those ten of 37 for a fix or a verdict.

## What it means for the flip

- DeepSeek caught every registered defect Claude caught, so on this set the operator's measure is met for the main
  defect. The counter-evidence to weigh is p2, s01-d3 and Claude's two unmatched findings; the pattern in the last
  three is DeepSeek under-grading or leaving out a conformance finding, not misreading the change. The decision stays
  the operator's.
- Cost to expect: about one PR in four held at merge at the window's rate, half of those for the missing pending
  lines. That half has a cheap fix: paste the output of scripts.roadmap.vp_evidence into the PR description before the
  first push. It matters more after the flip, because a REVISE now stands on its commit (rec-6477, #3276): editing the
  description afterwards does not clear it, and that takes a new commit.
- Reliability is better than in the window but not proven. Runs without a verdict were 25 percent then against a
  ceiling of 10 (rec-6290); on 2026-12-22 they were 2 of 28 final heads, both merged before the review posted
  (rec-6478), which rec-6457 now prevents; here they were 0 of 33. rec-6478 asks for a fresh count before the flip is
  planned.
- A wrong REVISE takes a new commit or an operator merge, because code_reviewer has no override route. rec-6478 owns
  deciding whether it gets one.
- Before the flip can bind: rec-6362 is open (a re-run can post an earlier attempt's verdict). rec-6457 (the merge
  waits for the run) and rec-6477 are on main, with rec-6477's live proof still to come.
- How a bad flip would show and be undone: rec-6478 keeps a blind post-merge Claude audit with named review triggers,
  which also covers the real, larger diffs this set cannot. Undoing it is a one-row PR,
  gates.code_reviewer.verdict_source back to in_session with the test that pins it, and the operator merges that PR,
  because the merge gate refuses it from an agent (Decision 264 cl.5).

## Cleanup

The eleven audit/ branches on the branch lines above are still on GitHub and can be deleted by the operator.
