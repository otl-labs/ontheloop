"""Run one persona in a local container, then deliver its telemetry rows and transcripts to the telemetry writer (rec-6092).

Usage: python -m scripts.personas.local_run <every src/persona_hosts/local_container/cli.py argument>
       python -m scripts.personas.local_run --resend DIR
       python -m scripts.personas.local_run --check DIR [DIR ...]
DIR is written first and delivery never changes it, but for delivery_status.txt's one line: "delivered rows=N blobs=M",
"failed <reason>" or "off <switch>". Exit: the host's own code when it is not 0; 5 when the run is good and its delivery is
not; else 0. A run that called no model has no transcript to lose. --resend sends DIR again whatever the switches say (the
writer drops rows it already holds). --check compares each DIR's row counts with
the writer's own and exits 5 when any differ. Prints run ids, counts and fixed tokens only.
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

from scripts.paths import current
from scripts.personas.transcript_stage import LOSS_CLASSES
from scripts.telemetry_capture import switch
from scripts.telemetry_capture.runner import _describe, _Sender, _Stop
from scripts.telemetry_capture.transport import Budget, CaptureUnavailable, WriterClient, make_client
from src.persona_hosts.local_container import cli
from src.turn_capture.host_run import parse_persona_host_run
from src.turn_capture.litellm_producer import Mapped, map_run
from src.turn_capture.litellm_transcripts import Transcripts, map_transcripts
from src.turn_capture.render import render_datetime

UNDELIVERED = 5
BUDGET_S = 180.0
STATUS = "delivery_status.txt"
LOSSES = (*LOSS_CLASSES, "content_absent")
Batches = list[tuple[str, list[dict[str, Any]]]]


class _Undelivered(Exception):
    pass


def off_reason(env: Mapping[str, str], root: Path) -> str | None:
    """The switch that deliberately stops delivery, else None; a capture.yaml that cannot be read is a failure, never off."""
    if env.get("OTL_TURN_CAPTURE") == "off":
        return "environment"
    if env.get("GITHUB_ACTIONS") == "true":
        return "github_actions"
    text, _ = switch.read_repo_file(root, switch.SWITCH_FILE)
    data = yaml.safe_load(text) if text is not None else None
    enabled = data.get("enabled") if isinstance(data, dict) else None
    if not isinstance(enabled, bool):
        raise _Undelivered("capture_switch_unreadable")
    return None if enabled else "capture_switch"


def _status_of_log(out: Path) -> str:
    return (out / "content_status.txt").read_text(encoding="utf-8").strip()


def build(out: Path) -> tuple[str, str, Batches, str | None]:
    """(project ref, run id, every row DIR's evidence maps to, the loss class that withheld the transcript rows)."""
    sidecar = (out / "host_run.json").read_bytes()
    host = parse_persona_host_run(sidecar)
    if host is None:
        raise _Undelivered("bad_sidecar")
    events = json.loads((out / "events.json").read_text(encoding="utf-8"))
    log = out / "content.jsonl"
    content = log.read_text(encoding="utf-8") if log.is_file() else None
    mapped = map_run(events, sidecar, content)
    if not isinstance(mapped, Mapped):
        raise _Undelivered("no_events" if events is None else f"events_{type(mapped).__name__.lower()}")
    transcripts = map_transcripts(events, sidecar, content)
    if not isinstance(transcripts, Transcripts):
        raise _Undelivered(f"transcripts_{type(transcripts).__name__.lower()}")
    loss = next((name for name in LOSSES if transcripts.diagnostics.get(name)), None)
    if loss == "content_absent" and not dict(mapped.batches)["telemetry_observations"] and _status_of_log(out) == "absent":
        loss = None
    batches: Batches = list(mapped.batches)
    if loss is None:
        # The writer refuses a request whose telemetry_sessions batch is not last (write_order).
        batches.insert(
            [table for table, _ in batches].index("telemetry_sessions"), ("telemetry_transcripts", transcripts.rows)
        )
    return host.project_ref, host.run_id, batches, loss


def _client() -> WriterClient:
    return make_client(os.environ, None, Budget.start(BUDGET_S))


def _send(out: Path) -> str:
    project_ref, _, batches, loss = build(out)
    client = _client()
    protocol, _ = _describe(client)
    diag: Counter[str] = Counter()
    sender = _Sender(client, protocol, project_ref, time.sleep, diag)
    sender.send(sender.items(batches), "grain_conflict")
    if loss is not None:
        raise _Undelivered(f"transcripts_{loss}")
    blobs = diag["blobs_uploaded"] + diag["blobs_existed"]
    return f"delivered rows={sum(len(rows) for _, rows in batches)} blobs={blobs}"


def _status(out: Path, line: str) -> None:
    try:
        (out / STATUS).write_text(line + "\n", encoding="utf-8")
    except OSError:
        pass


def deliver(out: Path, *, forced: bool = False) -> bool:
    """Send DIR's rows; True unless they should have arrived and did not."""
    _status(out, "failed interrupted")
    try:
        off = None if forced else off_reason(os.environ, current().project_root)
        line = f"off {off}" if off is not None else _send(out)
    except (_Undelivered, CaptureUnavailable, _Stop) as exc:
        line = f"failed {getattr(exc, 'reason', None) or exc}"
    except Exception as exc:  # noqa: BLE001 -- a delivery fault never costs the result; the class only, never the message
        line = f"failed error_{type(exc).__name__}"
    _status(out, line)
    print(f"LOCAL_PERSONA_DELIVERY {line}", file=sys.stderr)
    if line.startswith("failed"):
        print(f"re-send: bin/venv-python -m scripts.personas.local_run --resend {out}", file=sys.stderr)
    return not line.startswith("failed")


def _read_back(out: Path) -> str:
    """'<run id> delivered' when the writer holds exactly DIR's rows, else '<run id> differs' with each table's counts."""
    project_ref, run_id, batches, loss = build(out)
    session = dict(batches)["telemetry_sessions"][0]
    status, body = _client().invoke(
        {
            "action": "telemetry_probe",
            "project_ref": project_ref,
            "session_ref": session["entity_ref"],
            "session_started_at": render_datetime(session["session_started_at"]),
        }
    )
    if status != 200 or not isinstance(body, dict):
        raise _Undelivered(f"status_{status}")
    held = {table: (body.get("grain_counts") or {}).get(table, {}).get("rows", 0) for table, _ in batches}
    if loss is None and all(held[table] == len(rows) for table, rows in batches):
        return f"{run_id} delivered"
    return f"{run_id} differs " + " ".join(f"{table}={held[table]}/{len(rows)}" for table, rows in batches)


def check(outs: list[Path]) -> int:
    delivered = 0
    for out in outs:
        try:
            line = _read_back(out)
        except (_Undelivered, CaptureUnavailable) as exc:
            line = f"{out.name} unreadable {getattr(exc, 'reason', None) or exc}"
        except Exception as exc:  # noqa: BLE001 -- an unreadable DIR is not delivered; the class only, never the message
            line = f"{out.name} unreadable error_{type(exc).__name__}"
        delivered += line.endswith(" delivered")
        print(f"run={line}")
    print(f"LOCAL_PERSONA_CHECK runs={len(outs)} delivered={delivered} not_delivered={len(outs) - delivered}")
    return 0 if delivered == len(outs) else UNDELIVERED


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--check"] and len(argv) > 1:
        return check([Path(a) for a in argv[1:]])
    if argv[:1] == ["--resend"] and len(argv) == 2:
        return 0 if deliver(Path(argv[1]), forced=True) else UNDELIVERED
    out = cli.build_parser().parse_args(argv).out
    held = (out / "host_run.json").exists()
    code = cli.main(argv)
    if held or not (out / "host_run.json").is_file():
        return code
    return code if deliver(out) or code else UNDELIVERED


if __name__ == "__main__":
    sys.exit(main())
