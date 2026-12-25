"""Shared primitives for the scripts.ops_portal package.

Sole source of _SSO_PROFILE / _AWS_REGION and the local cache paths (Decision 124, mirroring
the scripts/checks/_common.py precedent from Decision 104); the decisions cache path comes from
scripts.sync.ops.cache_path. Callers resolve the project root at call time through scripts.paths.current(); no
submodule holds a file-location root. This module has no dependency on scripts.ops_data_portal so it never
participates in a load-time import cycle.
"""

from __future__ import annotations

from pathlib import Path

from scripts.sync.ops import cache_path

_SSO_PROFILE = "agent_platform"
_AWS_REGION = "eu-west-2"
# The recs read cache is retired (Decision 215); the path stays named for the write-ban guards and patch targets.
RECS_JSONL = Path("logs/.recommendations-log.jsonl")


def decisions_jsonl() -> Path:
    return cache_path("ops_decisions")
