"""Counts, import changes and a digest of a saved plan (terraform show -json); never a value. Standard library only."""

from __future__ import annotations

import collections
import hashlib
import json
import sys


def _kind(change: dict) -> str:
    return ("import " if change.get("importing") else "") + "+".join(change["actions"])


def _changed(change: dict) -> list[str]:
    before, after = change.get("before") or {}, change.get("after") or {}
    return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))


def summary(plan: dict) -> list[str]:
    # An unchanged resource is listed as no-op and dropped here; Terraform omits the key only when it lists nothing.
    rows = [r for r in plan.get("resource_changes", []) if r["change"]["actions"] != ["no-op"] or r["change"].get("importing")]
    counts = collections.Counter(f"{_kind(r['change'])} {r['type']}" for r in rows)
    lines = [f"COUNT {n} {kind}" for kind, n in sorted(counts.items())]
    lines += [
        f"IMPORT_CHANGE {r['address']} {','.join(_changed(r['change']))}"
        for r in rows
        if r["change"].get("importing") and "update" in r["change"]["actions"]
    ]
    body = "\n".join(sorted(f"{_kind(r['change'])} {r['address']}" for r in rows))
    return [*lines, f"PLAN_DIGEST {hashlib.sha256(body.encode()).hexdigest()}"]


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8") as handle:
        print("\n".join(summary(json.load(handle))))
