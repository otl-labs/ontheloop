# Orient guidance for this repository

Applies to the `orient` skill and the `/orient` command.

## Where a rule comes from

The seven-section reply rests on Decision 90 and the ad-hoc lane on audit B1-R4 (b), "never competing for the five roadmap
slots". Reversal conditions: audit SEQ-02, read by `scripts.preflight.decision_conditions.preflight_bucket()`. Awaiting
post-merge proof: rec-5863. Convergence health: CD.35 Wave 6 / T2.35. North-star numbers are never a stored metric: CD.47-r3.
Trust the label: the T2.20 lesson. The skill and the command cite this repository's Decision N as `otl-N`.

## Skill: Inputs, and command Step 2

Three more inputs, read from the preflight cache for the Status Digest lists below:

| Input | Source | Load method |
|---|---|---|
| Ratifiable CDs | preflight cache (`platform_roadmap.ratifiable_cds`) | Read preflight cache |
| Realized-but-pending CDs | preflight cache (`platform_roadmap.realized_but_pending_cds`) | Read preflight cache |
| Realization candidates | preflight cache (`platform_roadmap.realization_candidates`) | Read preflight cache |

The roadmap projection (`files_in_scope`, `depends_on`) is a pure-local `scripts.roadmap.platform_roadmap.load()` import,
distinct from the banned `-m scripts.roadmap.platform_roadmap` module entrypoint, which `/orient` never calls:

```bash
bin/venv-python -c "import json; from scripts.roadmap.platform_roadmap import load; data=load('docs/ROADMAP-PLATFORM.yaml'); ids={i['id'] for k in ('next_eligible','in_progress','blocked_on_cd') for i in json.load(open('ontheloop/.local/logs/.preflight-report.json')).get('platform_roadmap',{}).get(k,[])}; proj=[t.model_dump(include={'id','files_in_scope','depends_on','related_candidate_decisions'}) for t in data.tier_items if t.id in ids]; depends_index={t.id: t.depends_on for t in data.tier_items}; print(json.dumps({'candidates': proj, 'depends_index': depends_index}))"
```

## Skill: Tier Item Freshness Gate

The single authoritative definition lives in `docs/contracts/tier-item-lifecycle.yaml#tier_item_freshness_gate`.
`/orient` references the contract; it does not duplicate it.

## Skill: Deliverable Shape, section 1 (Status Digest)

**Parked-gated items**: if any gating CD.X also appears in `ratifiable_cds` (see below), point at the ratification lane instead of leaving it a dead end: "parked, gated by CD.X -- CD.X is ratifiable (see Ratifiable CDs)".

Render the next three lists after the parked-gated items and before the blocked-on-CD annotation.

**Ratifiable CDs** (candidate-decision-ratification lane, Decision 105): read `platform_roadmap.ratifiable_cds` from the preflight cache -- pending CDs carrying a truthy `realization_evidence` (set when someone has noticed the CD's gated work is realized/live). This is distinct from `blocked_on_cd`/parked-gated handling above, which is item-centric; this is CD-centric and surfaces even when no item is currently parked on the CD. List each as:
```
Ratifiable CDs: CD.6 (realized: <first ~80 chars of realization_evidence>) | CD.34 (realized: ...)
```
A CD appearing here is a candidate for a `/plan` session that drafts its ratifying Decision text (see `docs/contracts/candidate-decision-ratification.yaml#lane_steps.plan.draft`) -- ratification itself never happens in `/orient` (read-only) or without human sign-off. Do NOT surface a pending CD with no `realization_evidence` here even if it looks plausibly realized -- absence of the field means nobody has corroborated it yet (Decision 55: no unilateral judgement calls in a read-only surface).

**Realized-but-pending CDs** (close-audit-ulf-02 amendment, building on Decision 105): read `platform_roadmap.realized_but_pending_cds` from the preflight cache -- pending CDs whose free-text `detail` carries a `[Realized` prose marker but which have NOT (yet) been given a structured `realization_evidence` value. This is a lower-confidence, "needs corroboration/ratification-review" tier that sits BELOW the Ratifiable CDs list above: a prose annotation is not the same as someone deliberately corroborating the CD as ready (Decision 55). List each as:
```
Realized-but-pending (needs corroboration): CD.2 (hint: <realized_hint>) | CD.21 (hint: ...)
```
`/orient` ranks these as candidates for a human-confirmed `/plan` ratification session -- it never ratifies them itself (read-only, same discipline as Ratifiable CDs). Preserve the "do NOT surface a pending CD with no `realization_evidence` in the RATIFIABLE list" rule above unchanged: a CD promoted out of this list into Ratifiable CDs only once `realization_evidence` is actually set (typically at ratification time, when the prose marker is folded into the structured field).

**Realization candidates** (derived, lowest-confidence; audit PCD-01, building on Decision 105): read `platform_roadmap.realization_candidates` from the preflight cache -- pending CDs with no `realization_evidence` and no `[Realized` prose marker, whose every gated tier_item (or tier, via the same tier-shortcut gate-resolution used elsewhere) is `complete` or non-blocking (`reserved`/`deferred_post_mvp`), and whose detail does NOT match "fully superseded by CD.NN" (the supersession lane's). This is a third tier, strictly disjoint from and BELOW Realized-but-pending CDs above: candidates for evidence-writing in a human-confirmed `/plan` session, never a status /orient computes or writes itself. List each as:
```
Realization candidates (derived): CD.4 (gates: ...) | CD.5 (gates: ...)
```
That `/plan` session would also draft the ratifying Decision, separately (`docs/contracts/candidate-decision-ratification.yaml#lane_steps.plan.draft`).

## Skill: Deliverable Shape, section 2 (convergence health)

STALE PIPELINE ALERT recovery: approve the pending gated-apply run in GitHub Actions, or run terraform-apply-sandbox workflow_dispatch with acknowledge_red_commit naming the red commit SHA.

## Command: CI-RCA triage rendering

- **HARD BLOCK** row: the check that blocks work is `scripts.ci_rca.red_overlap` (Decision 226). A High rec is Track A: route it to `docs/contracts/red-main-recovery.yaml` `procedure.fast_lane_repair`, never a zero-th `/plan` prompt.
- **SOFT PROMPT** row, the stamp after the close: `bin/venv-python -c "from scripts.ops_portal.ci_rca_lifecycle import stamp_fixed_by_sha; stamp_fixed_by_sha('<id>', '<merge-sha>')"` per `docs/contracts/ci-rca-lifecycle.yaml` `closure_dependency.manual_route`. The satisfied verdict's route names `stamp_fixed_by_sha` too.
- Probe guard (N >= 3 trigger, item 1): a pytest selector is read-only only after BOTH `-p no:cacheprovider` AND `--randomly-seed=0` are appended to its pytest segment: `pyproject.toml`'s `addopts` carries `--randomly-seed=last`, and pytest-randomly asserts the cacheprovider plugin is present (`hasattr(config, "cache")`) whenever the seed resolves to the literal string `last` -- so `-p no:cacheprovider` alone hard-errors (`INTERNALERROR`) on every pytest acceptance command in this repo. Overriding the seed to a concrete value sidesteps that assertion (pytest-randomly only touches `config.cache` when the option equals `last`) while the run still writes no `.pytest_cache`.
- Bounded, timed probe (item 2), with a limit of 120 seconds:

```bash
bin/venv-python -c "
import json, time
from scripts.rec_relevance import evaluate_rec_relevance
report = json.load(open('ontheloop/.local/logs/.preflight-report.json'))
rec = <the rec dict from ci_rca_unresolved_recs, acceptance taken from the report entry>
start = time.monotonic()
verdict, evidence = evaluate_rec_relevance(
    rec, run_acceptance_probe=True, acceptance_timeout=120,
    recent_commits=report['recent_main_commits'],
)
elapsed = time.monotonic() - start
timed_out = elapsed >= 0.95 * 120
print(verdict, evidence, elapsed, timed_out)
"
```
