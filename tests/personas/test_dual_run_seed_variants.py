"""The isolated one-defect variant scorer over a real throwaway git repository and fixture findings rows."""

from __future__ import annotations

import dataclasses
import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.persona_contracts.findings import FindingRow
from scripts.personas import dual_run_seed_variants as variants
from scripts.personas import dual_run_seeds as seeds
from scripts.personas.dual_run import registration

ROOT = Path(__file__).resolve().parents[2]
PERSONA = "code_reviewer"
AGENT = "code-review"
REG_TEXT = (ROOT / registration.PATH).read_text(encoding="utf-8")
BASE_FILE = "def add(a, b):\n    return a + b\n\n\ndef clip(a, hi):\n    return min(a, hi)\n"
GIT_ENV = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
HIT = [("mod.py:2:a", "High")]
D2_LINES = [["+", "    return max(a, hi)"], ["-", "    return min(a, hi)"]]


def run(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", *GIT_ENV, *args], cwd=repo, capture_output=True, text=True, encoding="utf-8", check=True)
    return done.stdout


def commit(repo: Path, text: str, base: str) -> str:
    run(repo, "checkout", "--quiet", "--detach", base)
    (repo / "mod.py").write_text(text, encoding="utf-8")
    run(repo, "commit", "--quiet", "-am", "c")
    return run(repo, "rev-parse", "HEAD").strip()


class Env:
    def __init__(self, tmp_path: Path) -> None:
        self.dir = tmp_path
        self.repo = tmp_path / "repo"
        self.repo.mkdir()
        run(self.repo, "init", "--quiet", "-b", "main")
        (self.repo / "mod.py").write_text(BASE_FILE, encoding="utf-8")
        run(self.repo, "add", "-A")
        run(self.repo, "commit", "--quiet", "-m", "base")
        base = run(self.repo, "rev-parse", "HEAD").strip()
        d1_text = BASE_FILE.replace("return a + b", "return a - b")
        self.seed_head = commit(self.repo, d1_text.replace("return min(a, hi)", "return max(a, hi)"), base)
        self.head = commit(self.repo, d1_text, base)
        self.other = commit(self.repo, d1_text + "\nx = 1\n", base)
        self.bank = tmp_path / "bank"
        (self.bank / "patches").mkdir(parents=True)
        seed_patch = run(self.repo, "format-patch", "-1", "--stdout", self.seed_head)
        self.var_patch = run(self.repo, "format-patch", "-1", "--stdout", self.head)
        (self.bank / "patches" / "s1.patch").write_text(seed_patch, encoding="utf-8")
        (self.bank / "patches" / "d1.patch").write_text(self.var_patch, encoding="utf-8")
        self.seed_patch = seed_patch
        defect = {"file": "mod.py", "severity": "High", "origin": "mechanical", "dimension": "correctness", "reach": "in"}
        key = {
            "persona": PERSONA,
            "seeds": [
                {
                    "seed_id": "s1",
                    "patch": "s1.patch",
                    "patch_sha256": seeds.file_sha256(self.bank / "patches" / "s1.patch"),
                    "defects": [
                        {**defect, "defect_id": "d1", "anchor_text": "return a - b"},
                        {**defect, "defect_id": "d2", "anchor_text": "return max(a, hi)"},
                    ],
                }
            ],
        }
        self.key = self.bank / "key.yaml"
        self.key.write_text(yaml.safe_dump(key), encoding="utf-8")
        self.variants = self.bank / "variants.yaml"
        self.write_variants()

    def write_variants(self, reference: str = "hit", **over: Any) -> None:
        entry: dict[str, Any] = {
            "variant_id": "d1",
            "seed_id": "s1",
            "defect_id": "d1",
            "reference": reference,
            "patch": "d1.patch",
            "patch_sha256": seeds.file_sha256(self.bank / "patches" / "d1.patch"),
            "reverts": [{"defect_id": "d2", "lines": D2_LINES}],
        }
        entry.update(over)
        self.variants.write_text(yaml.safe_dump({"persona": PERSONA, "variants": [entry]}), encoding="utf-8")
        variants.REGISTERED[PERSONA] = seeds.file_sha256(self.variants)

    def sheet(self, *heads: str) -> Path:
        path = self.dir / "run.yaml"
        runs = [{"variant_id": "d1", "head_sha": h, "pr": 1, "branch": "audit/x"} for h in heads]
        path.write_text(yaml.safe_dump({"runs": runs}), encoding="utf-8")
        return path

    def findings(self, *lines: Any) -> Path:
        path = self.dir / "findings.jsonl"
        path.write_text("\n".join(x if isinstance(x, str) else json.dumps(x) for x in lines) + "\n", encoding="utf-8")
        return path

    def git(self) -> Any:
        real = registration.make_git(self.repo)

        def git(*args: str) -> str | None:
            if args[:2] == ("show", f"origin/main:{registration.PATH}"):
                return REG_TEXT
            if args[:2] == ("rev-parse", "origin/main:scripts/personas/dual_run"):
                return "treehash\n"
            if args[0] == "hash-object":
                return "blobsha\n"
            return real(*args)

        return git

    def score(self, sheet: Path, findings: Path) -> dict[str, Any]:
        return variants.score(
            PERSONA, self.variants, self.key, self.bank / "patches", sheet, findings, self.git(), Path(variants.__file__)
        )

    def one(self, sheet: Path, findings: Path) -> dict[str, Any]:
        return self.score(sheet, findings)["variants"][0]


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    e = Env(tmp_path)
    monkeypatch.setitem(seeds.REGISTERED, PERSONA, seeds.file_sha256(e.key))
    monkeypatch.setitem(variants.REGISTERED, PERSONA, seeds.file_sha256(e.variants))
    return e


def rows(lane: str, head: str, ref: int, found: list[tuple[str, str]] = (), **over: Any) -> list[dict[str, Any]]:  # type: ignore[assignment]
    common: dict[str, Any] = {
        "tenant_id": None,
        "project_id": None,
        "agent_run_id": None,
        "definition_sha256": None,
        "lane": lane,
        "origin": None,
        "subject_sha": head,
        "subject_dirty": False,
        "parse_status": "parsed",
        "projection_version": 1,
        "source_event_id": None,
        "run_ref": f"litellm:gha:{ref}/1" if lane == "actions" else f"run-{ref}",
        "run_outcome": "verdict",
        "failure_id": None,
        "served_model": None,
        "agent_type": AGENT,
    }
    common.update(over)
    verdict = "REVISE" if any(s in ("High", "Critical") for _a, s in found) else "PROCEED"
    head_row = FindingRow(
        finding_ordinal=0, kind="verdict", verdict=verdict, finding_id=None, severity=None, anchor=None, **common
    )
    out = [dataclasses.asdict(head_row)]
    for n, (anchor, severity) in enumerate(found, start=1):
        row = FindingRow(
            finding_ordinal=n, kind="finding", verdict=None, finding_id=f"f{n}", severity=severity, anchor=anchor, **common
        )
        out.append(dataclasses.asdict(row))
    return out


def attempts(head: str, *found: list[tuple[str, str]], **over: Any) -> list[dict[str, Any]]:
    return [r for n, f in enumerate(found, start=10) for r in rows("actions", head, n, f, **over)]


def test_a_variant_is_cleared_on_two_of_three_actions_hits(env: Env) -> None:
    found = env.findings(*attempts(env.head, HIT, [], HIT))
    out = env.one(env.sheet(env.head), found)
    assert (out["status"], out["hits"], len(out["attempts"])) == ("cleared", 2, 3)
    assert out["attempts"][0]["run_ref"] == "litellm:gha:10/1"
    assert env.score(env.sheet(env.head), found)["breaks"] == []


def test_a_variant_with_a_hit_reference_breaks_when_actions_hits_once_or_never(env: Env) -> None:
    for attempt_sets in ((HIT, [], []), ([], [], [])):
        out = env.score(env.sheet(env.head), env.findings(*attempts(env.head, *attempt_sets)))
        assert out["variants"][0]["status"] == "break" and out["breaks"] == ["d1"]


def test_a_masked_reference_needs_an_in_session_review_before_it_reads_break_or_recall_miss(env: Env) -> None:
    env.write_variants(reference="masked")
    sheet = env.sheet(env.head)
    miss = attempts(env.head, [], HIT, [])
    assert env.one(sheet, env.findings(*miss))["status"] == "reference_needed"
    hit = env.findings(*miss, *rows("in_session", env.head, 1, HIT))
    assert env.one(sheet, hit)["status"] == "break"
    none = env.one(sheet, env.findings(*miss, *rows("in_session", env.head, 1, [])))
    assert (none["status"], none["in_session"]) == ("recall_miss", "miss")


def test_fewer_than_three_attempts_is_incomplete(env: Env) -> None:
    out = env.one(env.sheet(env.head), env.findings(*attempts(env.head, HIT, HIT)))
    assert (out["status"], out["reasons"]) == ("incomplete", ["attempts_short"])
    failed = attempts(env.head, HIT, HIT) + rows("actions", env.head, 30, HIT, run_outcome="failed", parse_status="unparsed")
    assert env.one(env.sheet(env.head), env.findings(*failed))["status"] == "incomplete"


def test_incomplete_reasons_head_gap_mixed_configuration_and_replaced_rows(env: Env) -> None:
    three = attempts(env.head, HIT, HIT, HIT)
    assert env.one(env.sheet("f" * 40), env.findings(*three))["reasons"] == ["head_absent"]
    assert env.one(env.sheet(env.other), env.findings(*attempts(env.other, HIT, HIT, HIT)))["reasons"] == [
        "head_patch_mismatch"
    ]
    gap = {"gap": {"head_sha": env.head, "route": PERSONA, "reason": "cancelled"}}
    assert env.one(env.sheet(env.head), env.findings(*three, gap))["reasons"] == ["actions_gap"]
    mixed = attempts(env.head, HIT, HIT) + [{**r, "definition_sha256": "e" * 64} for r in rows("actions", env.head, 99, HIT)]
    assert env.one(env.sheet(env.head), env.findings(*mixed))["reasons"] == ["mixed_configuration"]
    env.write_variants(defect_id="d2")
    out = env.one(env.sheet(env.head), env.findings(*three))
    assert out["reasons"] == ["own_anchor_unresolved"]
    env.write_variants()
    both = env.score(env.sheet(env.other, env.head), env.findings(*three))
    assert both["replaced"] == [{"variant_id": "d1", "head": env.other}]


def test_a_mismatched_variants_digest_is_refused(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    shipped = re.search(
        r'^REGISTERED: dict\[str, str\] = \{\s*"code_reviewer": "([0-9a-f]{64})"', Path(variants.__file__).read_text(), re.M
    )
    assert shipped is not None
    sheet, found = env.sheet(env.head), env.findings(*attempts(env.head, HIT, HIT, HIT))
    variants.REGISTERED[PERSONA] = "1" * 64
    with pytest.raises(seeds.ScoreError, match="variants_digest_mismatch"):
        env.score(sheet, found)
    env.write_variants()
    seeds.REGISTERED[PERSONA] = "1" * 64
    with pytest.raises(seeds.ScoreError, match="key_digest_mismatch"):
        env.score(sheet, found)
    seeds.REGISTERED[PERSONA] = seeds.file_sha256(env.key)
    with pytest.raises(seeds.ScoreError, match="persona_unregistered"):
        variants.score("plan_critic", env.variants, env.key, None, sheet, found, env.git(), Path(variants.__file__))
    gone = ["--variants", str(env.variants) + ".gone"]
    assert variants.main(["digest", *gone], git=env.git()) == 1
    assert "variants_malformed" in capsys.readouterr().err
    assert variants.main(["digest", "--variants", str(env.variants)], git=env.git()) == 0
    assert capsys.readouterr().out.strip() == seeds.file_sha256(env.variants)
    with pytest.raises(seeds.ScoreError, match="variants_digest_mismatch"):
        variants.score(PERSONA, env.variants.with_name("no.yaml"), env.key, None, sheet, found, env.git(), Path("x"))


def test_refusals_for_patches_run_sheets_and_malformed_inputs(env: Env) -> None:
    sheet, found = env.sheet(env.head), env.findings(*attempts(env.head, HIT, HIT, HIT))
    (env.bank / "patches" / "d1.patch").write_text(env.var_patch + "x\n", encoding="utf-8")
    with pytest.raises(seeds.ScoreError, match="patch_digest_mismatch"):
        env.score(sheet, found)
    (env.bank / "patches" / "d1.patch").unlink()
    with pytest.raises(seeds.ScoreError, match="patch_missing"):
        env.score(sheet, found)
    (env.bank / "patches" / "d1.patch").write_text(env.var_patch, encoding="utf-8")
    env.write_variants()
    bad = env.dir / "bad.yaml"
    bad.write_text("runs: [1]", encoding="utf-8")
    with pytest.raises(seeds.ScoreError, match="run_sheet_malformed"):
        env.score(bad, found)
    bad.write_text(yaml.safe_dump({"runs": [{"variant_id": "zz", "head_sha": "a", "pr": 1}]}), encoding="utf-8")
    with pytest.raises(seeds.ScoreError, match="run_sheet_unknown_variant"):
        env.score(bad, found)
    bad.write_text("variants: nope", encoding="utf-8")
    with pytest.raises(seeds.ScoreError, match="variants_malformed"):
        variants.load_variants(bad)
    bad.write_text(yaml.safe_dump({"variants": [1]}), encoding="utf-8")
    with pytest.raises(seeds.ScoreError, match="variants_malformed"):
        variants.load_variants(bad)
    (env.bank / "patches" / "s1.patch").write_text(env.seed_patch + "x\n", encoding="utf-8")
    with pytest.raises(seeds.ScoreError, match="patch_digest_mismatch"):
        variants.anchor_causes(
            env.git(), seeds.load_key(env.key), env.variants, variants.load_variants(env.variants)["variants"][0], env.head
        )
    (env.bank / "patches" / "s1.patch").unlink()
    with pytest.raises(seeds.ScoreError, match="patch_missing"):
        variants.anchor_causes(
            env.git(), seeds.load_key(env.key), env.variants, variants.load_variants(env.variants)["variants"][0], env.head
        )
    (env.bank / "patches" / "s1.patch").write_text(env.seed_patch, encoding="utf-8")
    env.write_variants(defect_id="zz")
    with pytest.raises(seeds.ScoreError, match="variant_defect_unknown"):
        env.score(sheet, found)
    env.write_variants()
    with pytest.raises(seeds.ScoreError, match="registration_absent"):
        variants._registration_row(lambda *a: None, PERSONA)
    with pytest.raises(seeds.ScoreError, match="registration_invalid"):
        variants._registration_row(lambda *a: "persona: {}", PERSONA)


def test_anchors_refuses_a_variant_that_still_carries_another_plant(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    def anchors(rev: str, vid: str = "d1") -> int:
        args = ["anchors", "--variants", str(env.variants), "--key", str(env.key), "--variant-id", vid, "--rev", rev]
        return variants.main(args, git=env.git())

    assert anchors(env.head) == 0
    assert anchors("nonexistent") == 1
    assert "d1:own_anchor_unresolved" in capsys.readouterr().out
    assert anchors(env.seed_head) == 1
    assert "d2:sibling_present" in capsys.readouterr().out
    env.write_variants(reverts=[{"defect_id": "d2", "lines": []}])
    assert anchors(env.head) == 1 and "d2:reverts_empty" in capsys.readouterr().out
    env.write_variants(reverts=[{"defect_id": "d2", "lines": [["+", "not in the parent"]]}])
    assert anchors(env.head) == 1 and "d2:sibling_line_not_in_parent" in capsys.readouterr().out
    env.write_variants(reverts=[])
    assert anchors(env.head) == 1 and "d2:sibling_unlisted" in capsys.readouterr().out
    (env.bank / "patches" / "d1.patch").write_text(env.seed_patch, encoding="utf-8")
    env.write_variants()
    assert anchors(env.head) == 1 and "d2:sibling_present" in capsys.readouterr().out
    assert anchors(env.head, "zz") == 1 and "variant_unknown" in capsys.readouterr().err


def test_the_score_cli_prints_the_scored_object(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    args = ["score", "--persona", PERSONA, "--variants", str(env.variants), "--key", str(env.key)]
    args += ["--patches", str(env.bank / "patches"), "--run-sheet", str(env.sheet(env.head))]
    args += ["--findings", str(env.findings(*attempts(env.head, HIT, HIT, HIT)))]
    assert variants.main(args, git=env.git()) == 0
    assert json.loads(capsys.readouterr().out)["variants"][0]["status"] == "cleared"
    variants.REGISTERED[PERSONA] = "1" * 64
    assert variants.main(args, git=env.git()) == 1
    assert "variants_digest_mismatch" in capsys.readouterr().err


def re_expressed(env: Env, **over: Any) -> str:
    """A variant whose own change is a different line than the key's, anchored on its own added line."""
    base = run(env.repo, "rev-parse", f"{env.head}^").strip()
    head = commit(env.repo, BASE_FILE.replace("return min(a, hi)", "return min(a, hi - 1)"), base)
    patch = run(env.repo, "format-patch", "-1", "--stdout", head)
    (env.bank / "patches" / "alt.patch").write_text(patch, encoding="utf-8")
    parent = [["+", "    return a - b"], ["-", "    return a + b"]]
    fields: dict[str, Any] = {
        "patch": "alt.patch",
        "patch_sha256": seeds.file_sha256(env.bank / "patches" / "alt.patch"),
        "anchor": {"file": "mod.py", "anchor_text": "return min(a, hi - 1)"},
        "reverts": [{"defect_id": "d1", "lines": parent}, {"defect_id": "d2", "lines": [["+", "    return max(a, hi)"]]}],
    }
    env.fields = fields  # type: ignore[attr-defined]
    env.write_variants(**{**fields, **over})
    key = yaml.safe_load(env.key.read_text(encoding="utf-8"))
    key["seeds"][0]["defects"][0]["anchor_text"] = "no such line"
    env.key.write_text(yaml.safe_dump(key), encoding="utf-8")
    seeds.REGISTERED[PERSONA] = seeds.file_sha256(env.key)
    return head


def test_a_re_expressed_variant_resolves_its_own_anchor_and_needs_an_in_session_review(
    env: Env, capsys: pytest.CaptureFixture[str]
) -> None:
    head = re_expressed(env)
    here = [("mod.py:6:a", "High")]
    sheet = env.sheet(head)
    one = env.one(sheet, env.findings(*attempts(head, here, [], [])))
    assert (one["status"], one["reference"], one["re_expressed"], one["reasons"]) == ("reference_needed", "hit", True, [])
    assert env.one(sheet, env.findings(*attempts(head, here, here, []))).get("status") == "cleared"
    hit = env.findings(*attempts(head, here, [], []), *rows("in_session", head, 1, here))
    assert env.one(sheet, hit)["status"] == "break"
    miss = env.findings(*attempts(head, here, [], []), *rows("in_session", head, 1, []))
    assert env.one(sheet, miss)["status"] == "recall_miss"

    def causes(rev: str) -> tuple[int, str]:
        args = ["anchors", "--variants", str(env.variants), "--key", str(env.key), "--variant-id", "d1", "--rev", rev]
        return variants.main(args, git=env.git()), capsys.readouterr().out

    assert causes(head) == (0, "")
    env.write_variants(**{**env.fields, "anchor": {"file": "mod.py", "anchor_text": "def add(a, b):"}})
    code, out = causes(head)
    assert code == 1 and "d1:own_anchor_not_in_patch" in out
    env.write_variants(**{**env.fields, "anchor": {"file": "other.py", "anchor_text": "return min(a, hi - 1)"}})
    code, out = causes(head)
    assert code == 1 and "d1:own_anchor_not_in_patch" in out and "d1:own_anchor_unresolved" in out
    assert env.one(sheet, env.findings(*attempts(head, here, here, here)))["reasons"] == [
        "own_anchor_unresolved",
        "own_anchor_not_in_patch",
    ]
    env.write_variants(**{**env.fields, "reverts": []})
    assert "d1:sibling_unlisted" in causes(head)[1]
    for bad in ("text", {"file": "mod.py"}, {"file": 1, "anchor_text": "x"}):
        env.write_variants(**{**env.fields, "anchor": bad})
        args = ["anchors", "--variants", str(env.variants), "--key", str(env.key), "--variant-id", "d1"]
        assert variants.main(args, git=env.git()) == 1
        assert "variants_malformed" in capsys.readouterr().err


def test_a_re_expressed_variant_that_still_carries_the_parents_own_plant_is_refused(
    env: Env, capsys: pytest.CaptureFixture[str]
) -> None:
    parent = [["+", "    return a - b"], ["-", "    return a + b"]]
    reverts = [{"defect_id": "d1", "lines": parent}, {"defect_id": "d2", "lines": [["+", "    return max(a, hi)"]]}]
    env.write_variants(anchor={"file": "mod.py", "anchor_text": "return a - b"}, reverts=reverts)
    args = ["anchors", "--variants", str(env.variants), "--key", str(env.key), "--variant-id", "d1", "--rev", env.head]
    assert variants.main(args, git=env.git()) == 1
    assert "d1:sibling_present" in capsys.readouterr().out
