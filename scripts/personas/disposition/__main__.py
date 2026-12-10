"""CLI: python -m scripts.personas.disposition <subcommand> --dir <pass dir> (rec-5994).

Subcommands: packets, tells, sample, gate, records, coverage, report. --dir must resolve outside the repository checkout
(packets, cards, keys, texts and marks hold finding text; the repository is public). Exit 0 on success, 1 on a typed
error line naming a class word only, 2 for a refused --dir.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from scripts import paths
from scripts.personas import disposition as d

PERSONAS = ("plan_critic", "code_reviewer")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="disposition", description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["packets", "tells", "sample", "gate", "records", "coverage", "report"])
    parser.add_argument("--dir", required=True)
    parser.add_argument("--persona", choices=PERSONAS)
    parser.add_argument("--readback")
    parser.add_argument("--phase", choices=["fetch", "write"], default="fetch")
    parser.add_argument("--exclude", action="append", default=[])
    parser.add_argument("--seed", default="0")
    parser.add_argument("--n", type=int, default=20)
    parser.add_argument("--decisive", action="store_true")
    parser.add_argument("--planned", action="store_true")
    parser.add_argument("--profile", default=None)
    return parser


def dir_outside(directory: str, root: Path) -> Path | None:
    """The resolved pass dir, or None when it lies inside the checkout."""
    resolved = Path(directory).resolve()
    return None if resolved == root or root in resolved.parents else resolved


def _new_files(root: Path, persona: str) -> int:
    done = subprocess.run(
        ["git", "diff", "--name-only", "--diff-filter=A", "origin/main...HEAD", "--", f"audits/dual-run/{persona}/"],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return len([line for line in done.stdout.splitlines() if line.strip()])


def execute(args: argparse.Namespace, directory: Path, root: Path) -> int:
    personas = [args.persona] if args.persona else list(PERSONAS)
    if args.command == "packets":
        if args.phase == "fetch":
            d.fetch_phase(
                directory, args.persona, Path(args.readback), {e[:12] for e in args.exclude}, args.seed, args.profile
            )
        else:
            fetch = json.loads((directory / f"fetch-{args.persona}.json").read_text(encoding="utf-8"))
            titles = json.loads((directory / "titles.json").read_text(encoding="utf-8"))
            d.write_packets(fetch, titles.get(args.persona, titles), args.seed, directory)
    elif args.command == "tells":
        hits = d.tells(directory)
        print(f"tells {len(hits)}")
        for hit in hits:
            print(hit)
    elif args.command == "sample":
        chosen = d.sample_decisive(directory, args.n, args.seed) if args.decisive else d.sample(directory, args.n, args.seed)
        print(f"sample {len(chosen)}")
    elif args.command == "gate":
        out = d.run_gate(directory, root)
        print(f"gate {out['result']} rubric {out['rubric']} demoted {len(out['demoted'])} rerun {len(out['rerun_now'])}")
        for persona, classes in out["stats"].items():
            for mark, s in classes.items():
                kinds = " ".join(f"{k}={n}" for k, n in sorted(s["verified_by_kind"].items())) or "none"
                print(
                    f"  {persona} {mark} marks {s['marks']} verified {s['verified']} ({kinds}) "
                    f"unverified {s['unverified']} demoted {s['demoted']}"
                )
        for name in out["rerun_now"]:
            print(f"  rerun {name}")
        for name in out["structural"]:
            print(f"  structural {name}")
        return 0 if out["result"] == "PASS" else 1
    elif args.command == "records":
        d.require_gate(directory)
        for persona in personas:
            print(f"{persona} records {len(d.write_records(directory, persona, root))}")
    elif args.command == "coverage":
        out = d.coverage(directory, args.persona, Path(args.readback), root, _new_files(root, args.persona), args.planned)
        for label, n in sorted(out["counts"].items()):
            print(label, n)
        print(f"unaccounted {out['unaccounted']}")
        print(f"new_files {out['new_files']}")
        print(f"bound {out['bounded']} of {out['limit']} ({out['items']} items; {out['other']} beyond the unchecked kind)")
        if out["breach"]:
            print("breach " + " ".join(out["breach"]))
            return 1
    else:
        d.write_report(directory, root)
        print(f"report {directory / 'REPORT.md'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    root = paths.current().project_root.resolve()
    directory = dir_outside(args.dir, root)
    if directory is None:
        print("error: dir_inside_checkout", file=sys.stderr)
        return 2
    try:
        return execute(args, directory, root)
    except d.NoLimit:
        print("error: NoLimit no_limit_entry", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 -- the error line names a class, never a message or finding text
        print(
            f"error: {type(exc).__name__} {exc if isinstance(exc, (d.PacketError, ValueError)) else ''}".strip(),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
