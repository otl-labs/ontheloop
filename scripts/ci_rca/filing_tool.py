"""MCP stdio server with one tool, file_ci_rca_rec: the ci-rca agent files its records through it.

The tool files through the portal's file_rec_with_outcome with source ci_rca and status open. Each evidence bundle takes one
record, or the run takes one when it has no bundle; the slots file keeps that across restarts of this server within a job.
A refused field frees its slot so the agent can correct it. Any other failure keeps the slot, and the workflow's fallback
step files for a bundle left without a record.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

import anyio
import jsonschema
import mcp_types as types
import yaml

from scripts.agent_sdk.mcp_server import _error_result, _run_stdio
from scripts.paths import contract

if TYPE_CHECKING:
    from mcp.server.lowlevel import Server

SERVER_NAME = "ci-rca-filing"
TOOL_NAME = "file_ci_rca_rec"
SLOTS_FILE = Path("/tmp/ci-rca-filing-slots.json")
_BUNDLES_DIR = "/tmp/ci-rca-bundles"
_NO_BUNDLE = "no-bundle"
_SHA_RE = re.compile(r"[0-9a-f]{64}")
_MAX_ERROR_CHARS = 4000

_DESCRIPTION = (
    "File one ci_rca recommendation for one evidence bundle and return its rec_id. Pass bundle_sha256 when the run has "
    "bundles; leave it out when it has none. A refused field is named in the error and can be corrected and sent again; "
    "after any other error do not call again for that bundle."
)


class FilingRefused(Exception):
    """A refusal whose text the agent can act on."""


def _text(description: str) -> dict[str, Any]:
    return {"type": "string", "minLength": 1, "pattern": r"\S", "description": description}


def _object(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


def input_schema() -> dict[str, Any]:
    fields = yaml.safe_load(contract("ops_recommendations.yaml").read_text(encoding="utf-8"))["fields"]

    def choice(name: str, description: str) -> dict[str, Any]:
        return {
            "type": "string",
            "enum": list(fields[name]["dq_intent"]["accepted_values"]["values"]),
            "description": description,
        }

    gap = _object(
        {
            "earliest_viable_gate": _text("mirror of the bundle's value"),
            "actual_gate_that_caught_it": _text("mirror of the bundle's value; unknown when it is null"),
            "gap_explanation": _text("120-600 characters with a file:line citation"),
            "escape_mode": _text("mirror of the bundle's value"),
        },
        ["earliest_viable_gate", "actual_gate_that_caught_it", "gap_explanation"],
    )
    pair = _object({"job_id": {"type": "integer"}, "step_index": {"type": "integer"}}, ["job_id", "step_index"])
    rca = _object(
        {
            "schema_version": {"type": "integer", "enum": [2]},
            "proximate_cause": _text("100-600 characters"),
            "why_chain": {"type": "array", "items": _text("40-400 characters"), "minItems": 1},
            "why_chain_terminus_override": _object({"reason": _text("80-400 characters")}, ["reason"]),
            "detection_gap": gap,
            "recurrence_class": _text("novel, instance_of_known_pattern or regression"),
            "repair_track": _text("test_defect or product_regression"),
            "corrective_action": _text("100-600 characters"),
            "preventive_action": _text("100-800 characters; optional"),
            "prior_art_citation": _text("a rec or Decision id"),
            "rca_confidence": _text("high, medium, low or undetermined"),
            "escape_mode": _text("accepted because the guidance lists it; the record keeps only detection_gap's escape_mode"),
            "unobserved_steps": {"type": "array", "items": pair},
        },
        [
            "schema_version",
            "proximate_cause",
            "why_chain",
            "detection_gap",
            "recurrence_class",
            "repair_track",
            "corrective_action",
            "unobserved_steps",
        ],
    )
    rca["description"] = "The structured context from Step 4. The tool adds evidence_bundle_ref."
    return _object(
        {
            "bundle_sha256": {"type": "string", "description": "sha256 of the evidence bundle this record is for"},
            "title": _text("under 80 characters; the broken thing, not the symptom"),
            "file": _text("repo-relative path of the primary file implicated"),
            "context": _text("at least 100 characters: root cause with evidence"),
            "acceptance": _text("one inline command that proves the fix"),
            "effort": choice("effort", "effort estimate"),
            "priority": choice("priority", "Critical, or High for a Track A red"),
            "risk": choice("risk", "risk of the fix"),
            "rca": rca,
        },
        ["title", "file", "context", "acceptance", "effort", "priority", "rca"],
    )


def bundle_shas(bundles_dir: Path) -> list[str]:
    if not bundles_dir.is_dir():
        return []
    return sorted(p.stem for p in bundles_dir.glob("*.json"))


def _slot_for(sha: str, shas: list[str]) -> str:
    if not shas:
        if sha:
            raise FilingRefused("this run has no evidence bundle: leave bundle_sha256 out")
        return _NO_BUNDLE
    if sha not in shas or not _SHA_RE.fullmatch(sha):
        raise FilingRefused(f"bundle_sha256 must be one of: {', '.join(shas)}")
    return sha


def _read_slots(path: Path) -> dict[str, Optional[str]]:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _write_slots(path: Path, slots: dict[str, Optional[str]]) -> None:
    partial = path.with_name(path.name + ".partial")
    partial.write_text(json.dumps(slots), encoding="utf-8")
    os.replace(partial, path)


def _is_refusal(exc: Exception) -> bool:
    """A portal validation refusal; the ValueErrors raised for a lost or unreadable reply are not refusals."""
    return isinstance(exc, ValueError) and not isinstance(exc, (OSError, json.JSONDecodeError, UnicodeError))


def _file(arguments: dict[str, Any], sha: str) -> tuple[str, bool, Optional[str]]:
    from scripts.ci_rca.evidence import _PENDING_DIR  # noqa: PLC0415
    from scripts.ci_rca.fallback import _evidence_ref  # noqa: PLC0415
    from scripts.ops_data_portal import file_rec_with_outcome  # noqa: PLC0415

    fields = {k: arguments[k] for k in ("title", "file", "context", "acceptance", "effort", "priority")}
    if "risk" in arguments:
        fields["risk"] = arguments["risk"]
    fields.update(source="ci_rca", status="open")
    rca = json.loads(json.dumps(arguments["rca"]))
    if sha:
        rca["evidence_bundle_ref"] = _evidence_ref(sha, _PENDING_DIR)
    outcome = file_rec_with_outcome(fields, context_v2_json=rca)
    return outcome.rec_id, outcome.inserted, outcome.reason


def file_ci_rca_rec(arguments: dict[str, Any], *, bundles_dir: Path, slots_file: Path) -> dict[str, Any]:
    sha = arguments.get("bundle_sha256", "")
    slot = _slot_for(sha, bundle_shas(bundles_dir))
    slots = _read_slots(slots_file)
    if slot in slots:
        if slots[slot] is None:
            raise FilingRefused("an earlier filing for this bundle did not finish: do not file it again")
        return {"rec_id": slots[slot], "inserted": False, "reason": "already_filed"}
    _write_slots(slots_file, {**slots, slot: None})
    try:
        rec_id, inserted, reason = _file(arguments, sha)
    except Exception as exc:
        if not _is_refusal(exc):
            raise
        _write_slots(slots_file, slots)
        raise FilingRefused(str(exc)) from exc
    _write_slots(slots_file, {**slots, slot: rec_id})
    return {"rec_id": rec_id, "inserted": inserted, "reason": reason}


def call_tool(schema: dict[str, Any], name: str, arguments: dict[str, Any], *, slots_file: Path) -> types.CallToolResult:
    """Run one call and return a CallToolResult on every path; an unexpected error is reported by class name alone."""
    if name != TOOL_NAME:
        return _error_result(f"unknown tool: expected {TOOL_NAME}", {"error_type": "unknown_tool"})
    bundles_dir = Path(os.environ.get("CI_RCA_BUNDLE_EMIT_DIR") or _BUNDLES_DIR)
    try:
        jsonschema.validate(arguments, schema)
        with contextlib.redirect_stdout(sys.stderr):
            payload = file_ci_rca_rec(arguments, bundles_dir=bundles_dir, slots_file=slots_file)
    except jsonschema.ValidationError as exc:
        where = "/".join(str(p) for p in exc.absolute_path)
        text = f"refused: {where + ': ' if where else ''}{exc.message}"[:_MAX_ERROR_CHARS]
        return _error_result(text, {"error_type": "refused"})
    except FilingRefused as exc:
        return _error_result(f"refused: {exc}"[:_MAX_ERROR_CHARS], {"error_type": "refused"})
    except Exception as exc:  # noqa: BLE001 -- class-only text; the exception text may carry a URL or a value
        return _error_result(f"{TOOL_NAME} failed: class={type(exc).__name__}", {"error_type": "internal"})
    return types.CallToolResult(content=[types.TextContent(type="text", text=json.dumps(payload))], structured_content=payload)


def create_server(slots_file: Path = SLOTS_FILE) -> Server:
    from mcp.server.lowlevel import Server  # noqa: PLC0415 -- lazy: importing mcp loads fcntl off Windows

    schema = input_schema()
    tool = types.Tool(name=TOOL_NAME, description=_DESCRIPTION, input_schema=schema)

    async def _list_tools(_ctx: Any, _params: types.PaginatedRequestParams | None) -> types.ListToolsResult:
        return types.ListToolsResult(tools=[tool])

    async def _call_tool(_ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        return call_tool(schema, params.name, params.arguments or {}, slots_file=slots_file)

    server: Server = Server(SERVER_NAME, on_list_tools=_list_tools, on_call_tool=_call_tool)
    return server


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(prog="scripts.ci_rca.filing_tool")
    parser.add_argument("--slots-file", type=Path, default=SLOTS_FILE)
    args = parser.parse_args(argv)
    anyio.run(_run_stdio, create_server(args.slots_file))


if __name__ == "__main__":
    main()
