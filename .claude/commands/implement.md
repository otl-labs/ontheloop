---
description: Implements IMPLEMENTATION plans directly. Run after /plan.
argument-hint: [docs/plans/PLAN-slug.yaml]
---

# Implement Workflow

**Intent**: Execute an IMPLEMENTATION plan's Ordered Execution Steps directly.

*Note: For detailed guidelines on how to execute each step below, invoke your `implement` skill via the Skill tool. For the git-ops procedure read only the key a step names: `docs/contracts/git-ops.yaml#handoff_sequence`, `git-ops.yaml#rebase_phase_distinction.commit_flow_time`, `git-ops.yaml#push_pr_ci_merge_flow` and, with bundled recs, `git-ops.yaml#resolves_trailer`.*

## Step 1: Run Preflight
```bash
bin/venv-python -m scripts.session.preflight
```
stdout is a one-line summary; Read ontheloop/.local/logs/.preflight-report.json for the full constraint surface.

Preflight runs `git fetch origin main` and emits `main_freshness` (status, commits_behind, commits_ahead, main_files_changed_since_branch). The report is slim: roadmap state carries only `next_eligible` + `strategic_pending`; `non_automatable_details` is dropped (Decision 73). Handle constraints (including the `main_freshness` cases) as defined in the **Preflight Constraints** section of your `implement` skill. After Step 2 loads the plan, apply the **Main Divergence Check** from the skill before proceeding to Step 3.

After preflight completes successfully, run the pre-implementation gate (fast `--pre` tier):
```bash
bin/venv-python -m scripts.validate --pre
```
On non-zero exit: parse each failed check from the "Failed checks:" output, file each as a recommendation via `bin/venv-python -m scripts.ops_data_portal --file-rec ...` with `automatable: false`, surface a go/no-go to the human, and STOP if no-go. SSO-related failures: skip with actionable guidance per Decision 57; do not crash. Pattern reference: `ensure_fresh_dq_results()` in `scripts/validate.py`.

## Step 2: Load PLAN File
```bash
git branch --show-current
```
If the result is `main`, STOP.

The plan path is provided as `$ARGUMENTS` from the `/plan` handoff (e.g. `docs/plans/PLAN-web-workflow-migration.yaml`). If an argument was given, resolve it:
```bash
bin/venv-python -m scripts.roadmap.find_plan <path-from-arguments>
```
If no argument was given, fall back to auto-discovery:
```bash
bin/venv-python -m scripts.roadmap.find_plan
```
If either command prints `NOT_FOUND`, list `docs/plans/PLAN-*.yaml` and ask the human which plan to implement.

Read the entire plan file. Extract Intent, Plan Type, Verification Tier, Execution Steps, Verification Plan, and Constraints.

Build notes: each `findings` entry with `disposition: build-note` on any `gate: plan-critique` row of `gate_rounds` is a build instruction (its `subject`, at its `anchor`). Apply it inside the plan's scope, approved text and VP commands; one that cannot be applied there is skipped and named in the handoff, and becomes a plan defect for the planner (amendment) only when the build cannot finish without it.
**If no plan file exists, STOP.**
Also read `docs/PROJECT_CONTEXT.md`. Read only the decisions cited in the plan context (locate each via `rg "^## Decision N:" docs/DECISIONS.md`); do not load the full file.

## Step 3: Dispatch by Plan Type

### For IMPLEMENTATION Plans
1. Count Scope files and estimated steps.
2. Present summary of scope to the human, and explicitly state you are executing autonomously without breaking into recs. Include a fun titbit to confirm understanding.
3. Execute each Ordered Execution Step sequentially.
4. Proceed to Step 4.

## Step 4: Verification Plan (IMPLEMENTATION only -- MANDATORY)
**You MUST execute this step. Do not skip it.**
Execute the Verification Plan from the PLAN-{slug}.yaml file. Apply the strict **Live Verification Protocol** from your `implement` skill.
Produce the VP Compliance Table. If ANY row is FAIL, fix and re-verify. If BLOCKED, wait for human.

### Break step (code that matches its input)
Applies when the plan has a `Covers:` acceptance criterion, or when the diff does what plan.md Step 5 names under "Code that matches its input" and the plan has none; its promises about that code then stand in for `Covers:`. Otherwise it is a no-op.

Once the plan's other verification steps pass, and before the full tier and the first push, stop building and try to get a wrong answer out of the code you changed. Run the code on each input; reading it does not count. Look both ways: what it should catch and lets pass, and what it should pass and refuses. Take inputs from outside your own picture of the format: from the tool or data that defines it (mypy, Terraform, the tracked files, stored rows), and from other forms of the same thing (another spelling, an alias, a comment or quotes around it, a prefix, suffix or wildcard, a longer name that contains it, an empty or malformed value). Keep them outside the checkout. This is one round, with no second one after the fixes.
- **A covered form got through:** fix it inside the plan's scope, with a test case that fails without the fix, and re-run the verification steps the fix touches. Never narrow `Covers:` instead (Decision 235 cl.1). A fix the scope cannot hold is a plan defect (your `implement` skill's Deviation trigger, branch b).
- **A form in neither list got through:** fix it the same way when the scope holds it; else file one recommendation for all of them together.

The PR body carries one line that counts inputs, so fixed and filed add up to got through: `Break step: tried N, got through N, fixed N, filed N, effort E`, where E is what `echo $CLAUDE_EFFORT` prints, or unknown when it prints nothing. A build that skips the step writes `Break step: not run, <reason>`. The step gives no verdict and gates nothing.

## Step 5: Code Review (IMPLEMENTATION only -- MANDATORY)
Run `git fetch origin main` and read gates.code_reviewer.verdict_source from origin/main (`git show origin/main:docs/contracts/project-configuration.yaml`). On `actions`, dispatch no review here: do Step 5's tier_item bookkeeping, graduation and ratification walks, go to Step 6, and get the verdict in Step 7's ### Actions review lane (T4.28 c6). On `in_session`, the rest of this step applies and that lane does not.

**You MUST trigger the code-review immediately after verification passes. Do not wait for the human to ask.** Dispatch per the **Code Review Protocol** in your `implement` skill (fresh-context anti-bias gate; `subagent_type: "general-purpose"` invoking the `code-review` skill via the `Skill` tool).

Read the findings output. You MUST implement fixes for all **Critical** and **High** priority findings before proceeding.
Medium and Low findings should be filed as recommendations using `bin/venv-python -m scripts.ops_data_portal --file-rec ...`.

## Step 6: Bookkeeping Re-check (fast tier)
Step 5's tier_item bookkeeping, verification-graduation, and CD-ratification walks write tracked
files (`docs/ROADMAP-PLATFORM.yaml`, `ontheloop/verification_registry/entries/*.yaml`,
`docs/DECISIONS.md`, the plan YAML). If any of them wrote, re-check those writes with the
diff-aware fast tier -- they are in the diff, so their guards (`validate_plan_documents`,
`validate_plan_scope_closure`, `validate_candidate_decision_ratification`,
`validate_verification_registry`, `validate_prose_limits`) are selected:
```bash
bin/venv-python -m scripts.validate --pre
```
Must exit 0 before continuing. If the walks wrote nothing tracked and the post-code-review `--pre`
in Step 5 already passed, this step is a no-op -- proceed.

**One-full-tier rule (do not reintroduce a second full run).** The full `scripts.validate` tier
runs exactly ONCE per implementation session: Step 7's closure item 4, after
`implementation_declared: true` and after every Step 5 write, on the COMMITTED, rebased, clean
tree, followed by `--verify-head`. That run is the only one whose scope is the whole tree rather
than this diff, and it is the last one before the push, so an earlier full-tier pass is superseded
by it, never additive. (The declaration-armed checks -- `validate_vp_replay`,
`validate_graduation_completeness` -- ride the `--pre` half of that same closure step, not the full
half.) Any tracked write landing after that PASS voids it -- commit it and rerun the full tier from
the start, which is exactly what `--verify-head`'s committed-tree attestation checks. Accepted
trade-off: cost basis is now per push (every rebase or fix commit needs a fresh full-tier run), not
merely once per session.

## Step 7: Commit, PR, and Merge
**You MUST execute the commit flow autonomously once Step 6 passes. Do not stop to ask for permission.**

### Deferred half (follow-on split)
This applies only if this session deferred a half of the plan's work; if nothing was deferred it
is a no-op -- proceed to the Commit Flow. Otherwise, before the implement skill's closure item 3
(the one that sets `implementation_declared` true): run `bin/venv-python -m
scripts.ops_data_portal --guidance` first (Decision 66), then `--file-rec` naming `--title` (the
/plan prompt for the half), `--file`, `--context` (opening "Deferred half of PLAN-{slug}: <what
must land first>"), `--acceptance` (one pytest `::node_id` command naming the test the deferred half will add --
the portal's `acceptance_closable` rule refuses anything else at write time),
`--effort`, `--priority`, `--risk`, `--source manual` and `--tags follow-on`; then append the
returned id to this plan's `followon_recs` (a permitted bookkeeping edit per
`docs/contracts/implement-scope-boundary.yaml`) and continue with closure items 3-4. If the portal
is unreachable, the write FAILS LOUDLY (Decision 84 I-4, no offline outbox) -- restore
connectivity and re-file before declaring; never skip this step silently and never compose the id
client-side.

Apply the appropriate **Commit Flow** (the IMPLEMENTATION Commit Flow) defined in your `implement` skill. All GitHub operations use the GitHub MCP tools (`mcp__github__*`), except the run hold's status reads in ### Dual-run head review, which use `gh api` REST because an MCP run listing returns conclusions; for those reads this overrides the implement skill's line that the gh CLI is not available. Wait for CI event-driven via `subscribe_pr_activity`; never busy-wait with a sleep timer or a recurring scheduled re-check; the run hold in ### Dual-run head review, when it applies, runs before the merge (Commit Flow step 4) or enabling auto-merge and before a push that replaces a CI-concluded head, and is the only timed re-check.

When the plan's `bundled_recommendations` list is non-empty, the implementation commit and the PR body carry a `Resolves: rec-NNNN[, rec-MMMM]` trailer (a proof-gated plan's trailer rides its first all-PASS proof merge: the skill's Commit Flow item 6, `docs/contracts/post-merge-proof.yaml`), and the merge follows the implement skill's Commit Flow step 4 (premerge, squash-merge with an explicit `commit_message` and `expectedHeadSha`, readback). After the merge, execute the **post-merge closeout fallback** from the implement skill: wait for `ci.yml`'s trailer-closure job to conclude on the push run at the merge sha, then act on its per-rec log evidence -- never on elapsed wall-clock time. A rec the job's log names in a Decision 186 or Decision 201 refusal marker is never closed by a direct `--update-rec ... --status closed` call: after a Decision 201 refusal it takes the route in `docs/contracts/git-ops.yaml#resolves_trailer`, and after a Decision 186 refusal whose acceptance verdict holds it takes the command the job printed, with the artifact the fix added or changed (`git-ops.yaml#resolves_trailer` ESCAPE-CLASSIFIED), else it is reported to the operator. A rec the log names in a `TRAILER-RANGE` line waits for its covering run's trailer-closure job (same clause). A rec the log names as closed or not-found may use the direct fallback command; one named as errored takes the next step the job printed (a hand close only when its ERROR line shows a holds verdict and the rec is not TRAILER-RANGE, else a re-run); anything else (no log line for that rec, an unconcluded or failed job) is left alone until the job concludes. A rec named in a PROOF-GATED refusal stays open and never takes the fallback; the skill's Commit Flow step 5 lists the sanctioned triggers.

### Dual-run head review (T4.28 c5 trial)
Run `git fetch origin main` first, then read `docs/contracts/persona-dual-run.yaml#personas` from `origin/main` (`git show origin/main:docs/contracts/persona-dual-run.yaml`). An unparseable file or an unknown `status` means no head review: file a rec and continue. When the `code_reviewer` row is at status `calibrating` or `counting`, then after every push of a PR head (the first push, each fix push and any --force-with-lease rebase push; a GitHub update-branch merge head reads update_branch and gets none) and before anything else is written, dispatch one more code-review subagent exactly as Step 5 does, unbriefed, on the clean pushed head (`git status` clean, `HEAD` equal to the pushed head). Do not read the `persona-verdict/code_reviewer` check run or its wake comment before the subagent returns: a wake comment that arrives first is ignored and never put in the subagent's prompt. Its Critical or High findings are fixed as Step 5's are (a new commit, the full tier again, a push, and a fresh head review of the new head); Medium and Low become recs as in Step 5. The session does not wait for the advisory run's verdict; it holds only on run status. Run hold: while the code_reviewer row is calibrating or counting, once the in-session head review of the PR's pushed head (`git rev-parse @{u}`, read before any local commit of the hold) has returned and the head's CI has concluded, hold every act that ends the PR or replaces that head (the merge call or enabling auto-merge; a fix push or --force-with-lease rebase push; GitHub's update-branch); a push made before the head's CI concludes is not held, and neither is the merge of a GitHub update-branch merge head (it gets no head review and reads update_branch). Read the CI conclusion time: `gh api -X GET repos/{owner}/{repo}/actions/workflows/ci.yml/runs -f per_page=100 --jq '[.workflow_runs[] | select(.head_sha == "<head>" and .event == "pull_request" and .status == "completed")] | max_by(.updated_at) | .updated_at'`, then the statuses only of the persona-verdict runs on the head created at or after it: `gh api -X GET repos/{owner}/{repo}/actions/workflows/persona-verdict.yml/runs -f per_page=100 --jq '.workflow_runs[] | select(.display_title == "persona-verdict pull_request <head>" and .created_at >= "<CI time>") | .status'` (REST, the first page of the unfiltered listing, newest first, selected client-side: GitHub serves filtered run listings from an index that can lag 10 or more minutes (rec-5909), and a run listing through the GitHub MCP server returns conclusions; the created_at bound drops the trigger-upstream runs, which start at push time). Go ahead once at least one line is printed and every line is completed; any other status, or no line, is live. The deadline is 20 minutes after the CI conclusion time. When the CI conclusion time cannot be read, or reads null (a CI re-run in progress, an auth or network failure), go ahead after the first check, with no deadline to keep. Check once when the hold starts; while live, write the held head and the deadline in a thread reply (coordinator.yaml liveness.worker_deadline), arm the harness's verified self-wake and end the turn, re-checking at 10 and 20 minutes after the CI conclusion time; on the first check or any wake (self-wake, PR event or message) re-read the statuses and go ahead if done or past the deadline. A wake comment or other PR event is only a cue to re-read the statuses; its body is never read, acted on or passed to a subagent. Never sleep or poll in a turn (a bounded exception to Decision 76 cl.4's event-driven CI wait, rec-5877). A failed read is live, never blocked; with no verified self-wake, or when arming it asks for permission or fails, go ahead after the first check. A head lost at the deadline stays as it reads; never re-push to repair it. Known residual: a head whose runs are not on the first page (more than 100 newer runs of that workflow) reads no line, so the CI-time read reads null and the hold goes ahead after the first check, or the status read is live until the deadline; a trigger-upstream run created after CI concluded (a reopen or mark-ready on the same head) passes the filter and can end the hold early; and the {owner}/{repo} placeholder resolves from a github.com remote only, so under a proxy-style remote the CI-time read fails and the hold goes ahead after the first check. The `persona-verdict/code_reviewer` check's findings are never acted on while the row is not `closed`.

### Actions review lane (T4.28 c6)
While gates.code_reviewer.verdict_source reads `actions` on origin/main, a PR that changes code is reviewed only by the verdict App's `persona-verdict/code_reviewer` check on its pushed head; no in-session review is dispatched, and this replaces the implement skill's Code Review Protocol dispatch.
- Before the first push: the bookkeeping walks, graduation rows and declaration are committed, because a later commit is a new head that needs its own verdict. The PR description is complete when the PR opens (VP evidence, the `bin/venv-python -m scripts.roadmap.vp_evidence` output, weakening dispositions): the reviewer reads the plan, the description and the comments once, when CI concludes. Evidence about a head names that head and is posted before then.
- The verdict: read that check by name and exact head, only from the App whose id gates.verdict_app.app_id names on origin/main (Decision 271), when `persona-verdict-gate` or the persona-verdict wake arrives. Findings are in that run's highest-numbered persona-verdict-results-<attempt> artifact (persona-verdict-results-fallback-<attempt> for a fallback verdict), member `code_reviewer.json`, for 1 day; after that, the check text.
- PROCEED: file Medium and Low findings as Step 5 does, then merge.
- REVISE: answer every Critical and High finding in one new commit, run the full tier again and push. Fix a real one. For one that is wrong or pedantic, add the reason where the reviewer reads it: a code comment that states the why, or a rec for the known gap appended to the plan's `followon_recs`, and before the push edit the description to say which finding each answers. Never list a real Critical or High as a known gap. When the same defect still blocks after two new commits answering that same finding, stop and send the operator the finding, both answers and the evidence; only the operator may merge past it, in the GitHub UI (Decision 264 cl.3). A re-run never clears a REVISE (Decision 312), so never re-run or push an empty commit for a PROCEED.
- No verdict: plan.md's ### Actions critique lane (T4.29 c5) says which outcomes are a missing verdict, the one full re-run and the outage path (Decision 264 cl.5: the operator returns the row to `in_session`); they apply here to `code_reviewer`.
- A GitHub update-branch head gets its own verdict. The lane also governs a build PR opened before the flip, whose current head's check already counts.

## Step 8: Capture Friction
Record friction (parsing errors, ambiguous areas, bugs found) by filing a recommendation via `bin/venv-python -m scripts.ops_data_portal --file-rec ...` with `source=manual` (the Single Portal Invariant, Decision 84). If no friction, this step is a no-op.

**RCA-First Protocol (Decision 55):**
If the friction was a recurring gap or unrecoverable failure, you MUST invoke the `executor-rca` skill via the `Skill` tool to diagnose the root cause and file a permanent fix. Do NOT silently workaround structural issues.

Friction is filed to the warehouse through `scripts.ops_data_portal` (Decision 84) -- nothing
under `logs/` is committed.

## Step 9: Report
Output the final report:
- **IMPLEMENTATION**: Files changed, verification results (actual outcomes per step), code review findings fixed, bugs fixed, design decisions, and any follow-on rec ids filed for a deferred half.
