---
description: Interactive planning session. Run this before any implementation work. Clarifies intent, loads project context, checks phase alignment, and produces PLAN-{slug}.yaml — a self-contained implementation brief for the next agent chat. Use when starting a new feature, fix, or any code change.
model: opus[1m]
---

# Plan Workflow

**Intent**: Clarify the human's intent, orient against the project, and produce a complete self-contained `PLAN-{slug}.yaml` that any agent can execute without further interaction. Does not implement anything.

*Note: For detailed guidelines on complexity, verification tiers, preflight constraints, and the plan template, invoke your `planning` skill via the Skill tool. For the git-ops procedure read only the key a step names: branching `docs/contracts/git-ops.yaml#branching_topology`, rebase rules `git-ops.yaml#rebase_phase_distinction`, PR/CI/merge flow `git-ops.yaml#push_pr_ci_merge_flow`.*

## Step 1: Run Preflight

*Note: This workflow runs on Claude Opus 1M (opus[1m]). If the model indicator does not show Opus, run `/model opus[1m]` before proceeding -- the `model:` frontmatter applies for the current turn and reverts on the next prompt.*

```bash
bin/venv-python -m scripts.session.preflight
```

stdout is a one-line summary; Read logs/.preflight-report.json for the full constraint surface.

Preflight runs `git fetch origin main` and emits `main_freshness` (status, commits_behind, commits_ahead, main_files_changed_since_branch). Do NOT manually `git pull --rebase origin main` here -- that's a destructive operation on a feature branch and should only happen via the Step 4 Main Divergence Assessment (`docs/contracts/git-ops.yaml#rebase_phase_distinction.assessment_time`) after Scope is known and the human has chosen to rebase.

The report is slim by design: `platform_roadmap` carries only `next_eligible` + `strategic_pending`, and `non_automatable_details` is dropped (Decision 73 suspends per-rec review). If you need the dropped detail, call the underlying module directly (e.g., `bin/venv-python -m scripts.roadmap.platform_roadmap`).

Apply the exact condition-based responses (for `venv_ok`, `creds_status`, uncommitted changes, `main_freshness`, non-automatable recs, `data_quality`, etc.) as defined in the **Preflight Constraints** section of your `planning` skill.

The report includes `data_quality` (declarative check coverage and last run verdict). It answers: do we have quality assertions defined, and are those assertions passing? See the planning skill for interpretation rules.


## Step 2: Read Context
Use the preflight JSON `context` field (`roadmap_phase`, `open_decisions_count`, `recent_sessions`). `recent_sessions` comes from telemetry (sessions_window over 2 UTC days) and is null when `session_history.status` is unavailable, so read the status before relying on it; the newest entry may be the current session itself (state running). Read `docs/PROJECT_CONTEXT.md` fully.
If the request references a recommendation ID, fetch it with the ducklake-reads `recs_by_ids` verb, read briefing files if they exist, and load dependencies.

**Orientation and CI-RCA block:** see the planning skill's Roadmap Eligibility section for orientation responsibility and the HARD BLOCK conditions on open ci-rca recs -- run `/orient` first if no item has been chosen yet.

**Resume check:** if a `docs/plans/PLAN-*.yaml` matching the stated intent already exists on this branch (committed or not), present it and offer resume-at-step: Step 9 (uncritiqued), Step 11 (approved, unmerged), or discard and restart. Do not re-derive Steps 3-6 for an already-confirmed plan without human direction.

## Step 3: Clarify the Request
Decompose the input into Goal, Constraints, Acceptance criteria, Affected areas, and Phase alignment.
If vague, ask 2-5 questions. Watch for ROADMAP misalignment (the platform/product roadmap state is already in the preflight JSON `next_eligible` / `strategic_pending` fields). Decision-contradiction checking is delegated to the `decision-scout` subagent gate in Step 6 -- do NOT read `docs/DECISIONS.md` from the planning agent to look for contradictions, that's the full DECISIONS.md (large -- near its Decision 134 size ceiling), a cost the subagent avoids.
Suggest 3-5 open recommendations aligned with the task (`bin/venv-python -m scripts.recs_related` over the likely scope files). Work with no rec (a roadmap item or hint) gets one filed now (`--guidance`, then `--file-rec` naming the item in `--context`, Decision 66); it is the plan's primary rec.

## Step 4: Identify Affected Files
1. Locate source files with `bin/venv-python -m scripts.session.file_router <term>` (rows of `docs/contracts/file-router.yaml#routes`); never read the whole file.
2. Read those files and check `tests/` for existing test coverage.
3. Conduct an Infrastructure Assessment if `.tf` files are in scope.
4. Conduct a Lambda Deployment Assessment if Lambda-packaged files are in scope.
5. Conduct a Complexity Assessment. One plan delivers one outcome that can be verified and reverted on its own, under one primary rec. Split it into child recs (Step 8) only when its parts are independently valuable or can run in parallel, when a part edits another project's files, or when a part differs in risk class (an IAM trust change or a production step beside mechanical work). When the only pressure is delivery mechanics (an order a check forces, the fast-tier budget, a size cap the in-plan facade decomposition cannot absorb), the target is one plan delivered as at most three PRs merged in linear order; until rec-5411 gives every PR the build gates, a plan is one PR, so file child recs with an order edge instead. A design fork is not a split: settle it first (a blind consult, then the human) and plan the branch chosen. A near-cap shared file that another open plan also edits (the same lines, or growth that together exceeds its headroom) needs a dependency edge between the two plans' recs, or a split. `bin/venv-python -m scripts.checks.deps.selection_budget --paths <draft scope>` is a guardrail, not the trigger: declare a `breadth_waived` breadth in `context:`, and treat a `breach` (rare by design, Decision 208) as delivery mechanics, above. It prices only the test half: until rec-5389 lands, weigh the plan's hermetic VP replays against the 270s non-test half yourself, and until rec-5397 lands, a `breach` whose test-half high end equals its allowance is a rounding artefact.
6. Conduct a Data-Model Assessment (`docs/contracts/data-modeling-standard.yaml`) if a table, field_semantics entry, or warehouse write path is in scope.
7. Apply Decision 86 routing rule: route forward intent -> tier_items, rationale -> Decisions, field semantics -> contracts. No new standing prose-architecture docs under docs/. Full rule in your `planning` skill's Documentation Artefact Design section.
8. Conduct an Item-Outcome Assessment if the plan adds or changes a pipeline (code that takes items from a source and acts on each): read `docs/contracts/item-outcomes.yaml` in full and fill `item_outcomes`, including the drain arithmetic and the after-merge reconcile step; a plan that trips the check's trigger but moves no items says why in `not_pipeline_reason`.
*(Apply the exact assessment rules from your `planning` skill).*

## Step 5: Verification Tier and Verification Plan
Determine the Verification Tier (V1, V2, or V3).
Design the Verification Plan using the exact design guidelines and anti-patterns defined in your `planning` skill.
**Crucial**: Every VP step MUST include a `Command` column containing a literal shell command or Python one-liner.

## Step 6: Project Alignment
Project alignment is the decision-scout recon of active Decisions, then the human's alignment sign-off on the draft refined from its findings; the process is defined in `docs/contracts/project-alignment.yaml`.

### Decision Scout (MANDATORY, before sign-off)
**DO NOT present findings to the human until this gate completes.** Before the first round, run Step 7's branch check (STOP on `main`), write the draft to `docs/plans/PLAN-{slug}.yaml` with the slug (derived from the task), intent, plan_type, verification_tier, phase, scope, closes_criteria, amends, introduces and `cites` (the human's `dec:N` ids), then commit, push and open the draft plan PR with Step 8's commands. Step 8's blindness subsection applies from that moment, and an Actions plan_critic check on a head pushed before 'write the plan' is no critique round and is not read. Dispatch and handle verdicts per the planning skill's Decision Scout Gate (dispatch shape, example prompt, and NO_FLAGS/FLAGS_FOUND/BLOCK verdict handling all live there). Substitute the synthesis produced in Steps 3-5 into the dispatch and name the tracked plan in it. Dispatch each round on a clean pushed head (`git status` clean, HEAD equal to the pushed head) and write nothing in the checkout until it returns: the scout runs `plan_fingerprint` on the committed plan in the work tree, never a copy, and its final report carries that command's output beside its `PERSONA_RESULT` line. Record the `scout_input_fingerprint=` line the scout prints on that round's `gate_rounds` row, and set the draft's `cites` to the `cites=` line printed under it: the draft's own cites plus the scout's CITE ids, so a cite the scout left out stays. Commit the row, the cites and any folded flag as one head and push it after the push hold (Step 9's Dual-run critique pairing subsection); re-scout on that pushed head when its `plan_fingerprint` differs from the last scout row's, so the series ends on a head whose fingerprint equals its last row's. Only a hashed input moves the fingerprint (intent, scope paths, tier, plan type, cites, amends, introduces, each cited or amended Decision's text, the named roadmap items and the rows the scope touches, approved-text blocks on the Decisions, roadmap or north-star files, the north star), never context, verification_plan or another field `FIELD_CLASSES` excludes. A report without the `scout_input_fingerprint=` and `cites=` lines, or with FINGERPRINT-ERROR, is an incomplete gate.

### Alignment Sign-off
The draft plan is the tracked `docs/plans/PLAN-{slug}.yaml` on the open draft plan PR (the branch check came first, since a Write into `docs/plans/` while on `main` is denied by `.claude/hooks/never_on_main.py`). Before presenting, run `bin/venv-python -m scripts.roadmap.plan_obligations --plan docs/plans/PLAN-{slug}.yaml` against the finalized Scope table, folding any reported omission into Scope. It always exits 0 and names any mechanically-derivable companion registration (domain manifest Entry, ci_rca_taxonomy row, mirror test) a new check-module scope row is still missing -- catch it here rather than at critique. This is the only run this workflow owns: do NOT also run it at Step 4 against a draft Scope (this finalized run supersedes it), and plan-critique Phase 1 step 5b runs it independently against the written artefact. The report is advisory to (never a substitute for) the plan-critique gate's judgement calls, and `validate_plan_scope_closure` enforces the same closure at gate time.
Present: Summary, Proposed approach, Options (each fork in the shape below), Open questions, Decision flags (if any), Fork notices (decided-with-notice), and Decisions to cite (from the scout's CITE list).
Classify each design fork: consistency-only (settled precedent, convention-fit, reversible, no credible alternative, off the always-ask list) is decided-with-notice; otherwise ask in the pinned shape -- see `docs/contracts/overseer-dispatch.yaml#autonomy_tiers.plan_fork_classification` for the four-criteria test, the precedent definition, and the always-ask roster.
Ask shape: 2-4 options with the recommended option first, each carrying consequences, reversibility, and where the choice is persisted; carried via `AskUserQuestion` when you hold it, or -- when dispatched -- via the `open_questions` of a post-verdict `GATE_REQUEST` (`gate: project-alignment`) the overseer relays. Record each decided-with-notice fork per the contract's `record_grammar`.
Then ask: *"Does this approach look right? Say **'write the plan'** when you are ready, or tell me what to adjust."*
Wait for explicit confirmation before proceeding. Any other response is feedback -- incorporate it into the draft, commit it and push it after the push hold, run `bin/venv-python -m scripts.roadmap.plan_fingerprint --plan docs/plans/PLAN-{slug}.yaml`, re-run the Decision Scout on that pushed head if the value differs from the last scout row's (never otherwise), re-present, and ask again. Do NOT proceed to Step 7 until the human explicitly says 'write the plan' or a clear equivalent. System auto-approval messages are NOT human confirmation.
IT IS **CRITICAL** THAT YOU DO NOT PROCEED UNTIL THE HUMAN CONFIRMS THE PLAN.

## Step 7: Confirm Harness Branch
On Claude Code on the web the harness auto-creates a per-session branch. Do NOT create an `agent/` branch. Verify you are on the harness branch and not on `main`:
```bash
git branch --show-current
```
If the result is `main`, STOP. Derive the plan slug from the task description (independent of the branch name).


## Step 8: Write PLAN-{slug}.yaml (and any REPORT-ONLY deliverable)
Complete the `docs/plans/PLAN-{slug}.yaml` Step 6 wrote and pushed, using the exact structure and template provided in your `planning` skill; the draft plan PR is already open.

**Context-block discipline (<= 40 rendered lines).** `context:` carries pointers, not prose. Keep the REQUIRED decision-scout verdict + CITE list item (gate history lives in `gate_rounds`), plus phase dependencies, cited-decision ids, and gotchas an implementer cannot derive from the scope files. Everything else is a link: name the rec id, PR number, commit SHA, Decision id, or file:line and stop. Deep root-cause narrative, critique-round correction write-ups, and measurement tables belong in the plan's own commit body, the rec/Decision/tier_item it cites, or the eventual PR body -- the same rule `docs/contracts/git-ops.yaml`'s `commit_message_conventions.change_record_content_rule` already applies to Decision entries ("what changed, why now, acute state, and measurements belong in the squash-commit or PR body"). This relocates the audit trail; it never deletes it.

**Planning-time split.** Applies only if the human confirmed a split at sign-off or chose split at a Step 9 escalation (in either case delete the written plan and any sidecar from the branch, and close the draft plan PR rather than pushing the deletion onto it; an abandon at sign-off or at an escalation closes the draft PR the same way); otherwise it is a no-op. Run `bin/venv-python -m scripts.ops_data_portal --guidance` (Decision 66), then `--file-rec` once per child, in dependency order (the writer refuses a dangling dependency), each one outcome a fresh planner can plan from its rec alone: `--context` opens "Split of rec-NNNN: <its edge>" and carries what that planner needs, `--acceptance` is a discriminating oracle, `--source planning`, `--tags split-of-rec-NNNN`, and `--dependencies` names each sibling that must land first. Then `--update-rec rec-NNNN --dependencies <its existing dependencies and every child>`: the parent stays open as the umbrella, becomes eligible only when every child has closed, and is then closed when its own acceptance holds or taken to the human when it does not (Decision 247, children-miss-parent). Read every write back with `recs_by_ids`. A rec that carries a `split-of-rec-` tag is never split again: take it to the human (Decision 247 cl.5). Then stop: end the run `decomposed`, plan no child, and hand the child ids to the coordinator (Decision 247 cl.3). `followon_recs` is not a split: it is written only if this plan defers a half at build time (`implement.md` Step 7).

**If Plan Type is REPORT-ONLY:** Additionally write the report deliverable file(s) referenced in the PLAN's Scope table (e.g. `docs/REPORT-{slug}.md`). The deliverable IS the substantive output of a REPORT-ONLY plan; the PLAN file itself is just the planning artefact that points at it. Both files land in the same initial commit.

After writing, commit to the branch and push immediately (after the push hold once a head is pushed), so no unpushed commit spans a gate turn boundary:
```bash
git add docs/plans/PLAN-{slug}.yaml   # plus any REPORT-ONLY deliverable file(s)
git commit -m "plan({slug}): initial plan"
git push -u origin HEAD
```

Then open the plan PR as a draft unless one is already open for the branch: `mcp__github__create_pull_request(owner, repo, head=<this branch>, base="main", title="plan({slug}): <summary>", body="Plan authored by /plan agent.", draft=true)` (the same body Step 11 names); every later push lands on it. A draft is exempt from `coordinator.yaml`'s plan_pr row precondition to run validate_plan_documents, which reads "before marking the plan PR ready" and applies at Step 11's mark-ready, since a draft's `gate_rounds` are incomplete by design.

### Dual-run blindness (T4.29 c4, T4.30 c4)
While `docs/contracts/persona-dual-run.yaml` on origin/main has a plan persona's row (decision_scout, plan_critic) at status `calibrating` or `counting`, act only on that persona's in-session gate findings: never read its advisory persona-verdict check run or wake comment, and never put either in a subagent's prompt. Run `git fetch origin main` first; an unparseable registration means the rule applies. The push hold's status-only run listing (the pairing subsection below) is the only permitted read of the persona-verdict workflow.

## Step 9: Plan Critique Gate (MANDATORY)
**DO NOT output the completion message until this step completes.**
Invoke per the planning skill's Critique Gate, or, when gates.plan_critic.verdict_source reads actions on origin/main, run the Actions critique lane below instead of that dispatch (dispatch shape, example prompt, context files, and verdict handling all live there). Before every dispatch, including the first and after writing an approved-text sidecar, recompute `bin/venv-python -m scripts.roadmap.plan_fingerprint --plan docs/plans/PLAN-{slug}.yaml` and re-run the Decision Scout first, on the pushed head after the push, when it differs from the last scout row's value; `validate --pre` fails the plan with "re-scout required" until it matches. Substitute `{slug}` with the actual branch slug. Loop on REVISE per the skill's finding-shaped Convergence rule; the first PROCEED ends the loop with no confirming round, its wording nits applied and its other nits recorded as build notes; after applying them, recompute `plan_fingerprint` and re-run the Decision Scout if it moved. Escalation (an oscillation interrupt, a third blocking finding on one plan row (the anchor up to its first `]`) or sidecar block or a REVISE at the sixth round in one series, a disputed blocking finding, or a fix that changes approved scope, tier or a cited Decision) offers accept-with-deferral / re-scope / split / abandon / one more round (the human's menu; a routed consult chooses only one more round); split means split the plan per Step 8's Planning-time split. An open escalation stops the loop until the human answers, or the consult a convergence escalation (the planning skill's Escalate rule). Record every round in the plan's `gate_rounds`. Proceed on a PROCEED that ends the loop. Commit each revision immediately and push it at once, or after the push hold in the Dual-run critique pairing subsection when it applies (a plain `git push` fast-forwards, since revision commits are additive). Never rewrite the history of an open plan PR (no rebase, amend or force-push at any step or on any wake, including a dependency wake's "pull, rebase, continue"): bring main in by GitHub's update-branch (`PUT repos/{owner}/{repo}/pulls/{n}/update-branch`), then `git pull --ff-only`, because a rewrite drops critiqued heads, and with them any break, from the only head list the dual-run tool reads.

### Dual-run critique pairing (T4.29 c4 trial)
Run `git fetch origin main` and read `docs/contracts/persona-dual-run.yaml#personas.plan_critic` from origin/main (`git show origin/main:docs/contracts/persona-dual-run.yaml`). An unparseable file or an unknown status means no trial: file a rec and continue. While the status is `calibrating` or `counting`: dispatch each critique only on a clean pushed head (`git status` clean, HEAD equal to the pushed head), with any re-scout row, wording-check row or other bookkeeping already in that pushed commit, and write nothing in the checkout until that critique returns (the critic reads the shared checkout, so a write mid-run makes the round `subject_dirty` and unpaired); at most one head per round once the scout row matches (an uncritiqued pushed head leaves the PR uncounted as unreviewed_head); do not read the persona-verdict/plan_critic check, its comments or any PR activity before the series' PROCEED is recorded, as `### Dual-run blindness (T4.29 c4, T4.30 c4)` above says (cited, not restated); `gate_rounds` critique rows carry in-session findings only.

Push hold: while either plan persona row (decision_scout, plan_critic) is `calibrating` or `counting` on origin/main, before any act that starts a new persona-verdict run on the open plan PR (pushing a new head: a REVISE fix, applied PROCEED nits, each push in Step 10 and Step 11; Step 11's update-branch; Step 11's mark-ready), commit locally and read only the statuses of the previous pushed head's runs, the previous head being `git rev-parse @{u}` read before any local commit of the hold: `gh api -X GET repos/{owner}/{repo}/actions/workflows/persona-verdict.yml/runs -f per_page=100 --jq '.workflow_runs[] | select(.display_title == "persona-verdict pull_request <previous head>") | .status'` (REST, the first page of the unfiltered listing, newest first, selected client-side: GitHub serves filtered run listings from an index that can lag 10 or more minutes (rec-5909), and a run listing through the GitHub MCP server returns conclusions). Go ahead once at least one line is printed and every line is `completed`; any other status, or no line, is live. Check once when the hold starts; while live, write the wait and its deadline (`coordinator.yaml` `liveness.worker_deadline`), arm the harness's verified self-wake and end the turn, re-checking at 5, 10 and 20 minutes after the hold began, and go ahead at 20 minutes whatever the status; never sleep or poll in a turn, and never wake on PR activity or the wake comment, which carry the verdict (a bounded exception to Decision 76 cl.4's event-driven CI wait, rec-5877). With no verified self-wake, or when arming it asks for permission or fails, go ahead after the first check. During a hold dispatch no critique and push once: the fix, any re-scout row and bookkeeping go up as one head. A head lost at the 20-minute cap stays `cancelled_by_push`; never re-push to repair it. Known residual: a previous head whose runs are not on the first page (more than 100 newer persona-verdict runs) reads no line and is live until the 20-minute cap; the CI-upstream run carries the same title, so in a rare ordering the hold ends before the trigger-upstream run starts. The hold reads both rows' statuses from origin/main and applies even where the `plan_critic` clause above does not (a counting decision_scout row still holds).

### Actions critique lane (T4.29 c5)
Run `git fetch origin main` and read gates.plan_critic.verdict_source from origin/main (`git show origin/main:docs/contracts/project-configuration.yaml`). On `in_session` the planning skill's dispatch applies and nothing below does. On `actions` each round is the verdict App's `persona-verdict/plan_critic` check on the pushed head, with no in-session dispatch. Read only that check, by name and head and only from the App whose id gates.verdict_app.app_id names on origin/main (Decision 271), on a self-wake at 10, 20 and 30 minutes after the push; never the decision_scout check, the wake comment or PR activity while the decision_scout row is `calibrating` or `counting`. A missing verdict means the head's persona-verdict run concluded without an App plan_critic check, or no run started: re-run failed jobs once (`POST repos/{owner}/{repo}/actions/runs/{run_id}/rerun-failed-jobs`), then take the outage path (tell the coordinator; Decision 264 cl.5's operator-merged return to `in_session`). A "re-scout required" check is no round: re-scout, then push.
- Record each round in `gate_rounds` (gate_run_id = the check run URL) in the next pushed head. Read its findings from that run's persona-verdict-results artifact, member `plan_critic.json` only (each finding's detail and suggestion; the check text carries ids and titles only), within the artifact's 1-day retention; a fallback-role verdict's findings are in the persona-verdict-results-fallback artifact's `plan_critic.json`. With no artifact the round is revised from the check text and its findings' subjects say so.
- Bookkeeping heads: a REVISE on a head that differs from the last PROCEED head only in `gate_rounds` and applied wording is a round once; a second escalates to Step 9's Escalation, where a consult may choose only one more round (Decision 287) and only the operator's T4.32 c6 override (scripts/personas/override.py) releases a held REVISE on the merge head (Decision 264 cl.3: no agent override). Never re-push for a PROCEED. The first PROCEED is recorded, with its applied wording, in exactly one bookkeeping head, which needs its own Actions PROCEED for the merge gate; that PROCEED is not recorded.
- A series begun in-session before the flip continues here from its next round. The `plan_fingerprint` check runs before every push, not before every dispatch. The lane governs every plan PR, an amendment-mode PR (the planning skill's Amendment mode) included.

Note: this gate reviews the PLAN artefact, not the report deliverable. For REPORT-ONLY plans, the deliverable gets its own critique in Step 10.

## Step 10: Multi-Perspective Report Critique Gate (REPORT-ONLY only, MANDATORY)
**If Plan Type is IMPLEMENTATION, SKIP this step entirely and proceed to Step 11.**

For REPORT-ONLY plans, the Step 9 plan-critique gate reviewed the planning artefact (PLAN-{slug}.yaml) but NOT the report deliverable itself, which needs its own independent zero-context critique.

Apply the **Report Critique Gate** methodology from your `planning` skill (perspectives, dispatch shape, convergence rule, and iteration protocol all live there). Commit each revision immediately and push it at once, or after the push hold in the Dual-run critique pairing subsection when it applies (a plain `git push` fast-forwards, since revision commits are additive).

## Step 11: Commit approved PLAN-{slug}.yaml and merge to main
After all critique gates have approved the work, commit any uncommitted changes to the branch:
```bash
git add docs/plans/PLAN-{slug}.yaml   # plus any REPORT-ONLY deliverable file(s)
git commit -m "plan({slug}): approved plan"
```
If revisions were committed incrementally during Step 10's iteration loop, this commit may be empty -- in that case, skip it. If it is non-empty, push it first (a plain `git push`, after the push hold when it applies).

Then merge the plan to `main` so the next `/implement` session can read it by explicit path. The plan PR is already open as a draft (Step 8), so its history is never rewritten. Use the same event-driven flow defined in the `implement` skill's Commit Flows:
1. Items 1, 2 and 3 each run after the push hold in the Dual-run critique pairing subsection when it applies. When the branch is behind main, bring main in with GitHub's update-branch (`PUT repos/{owner}/{repo}/pulls/{n}/update-branch`, the merge gate's remedy; a web-flow merge commit the dual-run tool reads as `update_branch`), then `git pull --ff-only`; recompute `plan_fingerprint` and, if it moved, re-run the Decision Scout and record its row. An update-branch merge conflict stops Step 11 and is reported to the coordinator, never resolved by a rebase
2. `git push` (a plain push; the branch was already pushed in Step 8/9/10 and the PR is open)
3. Mark the draft ready: the GitHub MCP server's ready-for-review call, or GraphQL `markPullRequestReadyForReview` (REST PATCH cannot un-draft); mark-ready starts no new critic run (route.py _existing_verdict skips a same-head re-run)
4. `mcp__github__subscribe_pr_activity(...)` and end the turn -- CI completion arrives as a webhook event.
5. On green CI wake: `bin/venv-python -m scripts.session.merge_pr --pr N --sha <head>` + `mcp__github__unsubscribe_pr_activity(...)`; a gate refusal is reported, never worked around.

## Step 12: Confirm
Emit the Plan-Type-specific confirmation message from the planning skill's Confirmation Messages section, naming the explicit plan path so the human can paste it directly.

STOP! The planning agent's mission is now complete. Perform no further actions.
