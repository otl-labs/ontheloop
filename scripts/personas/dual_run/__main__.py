"""CLI: python -m scripts.personas.dual_run --persona code_reviewer --day-from D --day-to D [--profile P].

Read-only. Prints one JSON object (see readback.read_back). Exit 0 on success, 1 on a typed error line naming a class
word only, never a body, token or value.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from scripts.persona_contracts import findings_read
from scripts.persona_contracts.findings_read import ReadError
from scripts.personas import resolve_pr
from scripts.personas.dual_run import gather, gitio, pairing, readback, registration, sources
from scripts.personas.dual_run.gitio import GitError
from scripts.personas.dual_run.registration import RegistrationError

ROOT = Path(__file__).resolve().parents[3]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dual_run", description=__doc__.splitlines()[0])
    parser.add_argument("--persona", required=True)
    parser.add_argument("--day-from", required=True)
    parser.add_argument("--day-to", required=True)
    parser.add_argument("--profile", default=None)
    return parser


def _github_get(path: str) -> tuple[int, bytes]:
    return resolve_pr.request("GET", path, os.environ.get("GH_TOKEN"))


def run(persona: str, day_from: str, day_to: str, profile: str | None, root: Path = ROOT) -> dict[str, object]:
    findings_read._days(day_from, day_to)
    git = gitio.make_git(root)
    reg = registration.load_registration(git, persona)
    repo = os.environ.get("GITHUB_REPOSITORY", findings_read.DEFAULT_REPO)
    numbers, first = gather.window_pr_numbers(_github_get, repo, day_from, day_to)
    earliest = min(first.values(), default=None)
    pr_day = gather.day_of(earliest) if earliest is not None else day_from
    from scripts.telemetry_capture import read_route

    key = findings_read._registry_keys()[persona]
    actions_rows, _gaps = findings_read.read_actions(
        _github_get, repo, findings_read.verdict_app_id(root), min(pr_day, day_from), day_to
    )
    lookback = gather.lookback_day(earliest) if earliest is not None else day_from
    in_rows = findings_read.read_in_session(
        read_route.make_routed_reader(profile).named, read_route.content_reader(profile), min(lookback, day_from), day_to
    )
    actions = gather.reviews_by_head(actions_rows, key, "actions")
    in_session = gather.reviews_by_head(in_rows, key, "in_session")
    prs = [gather.pr_facts(_github_get, repo, n, actions, in_session) for n in numbers]
    ctx = pairing.Context(reg.row, sources.branch_prefixes(git), sources.advisory_reader(git, "code_reviewer"))
    outcomes = readback.pair_window(prs, ctx)
    until = (datetime.fromisoformat(day_to).replace(tzinfo=UTC) + timedelta(days=1)).timestamp()
    return readback.read_back(
        git,
        reg,
        outcomes,
        window={"day_from": day_from, "day_to": day_to},
        until=until,
        main_resets=sources.main_resets(git, persona),
        judge_tree=gitio.tree_hash(git, gitio.REF, sources.JUDGE_DIR),
    )


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        result = run(args.persona, args.day_from, args.day_to, args.profile)
    except (ReadError, RegistrationError, GitError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 -- the error line names a class, never a message, URL or value
        print(f"error: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(json.dumps(result, default=str, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
