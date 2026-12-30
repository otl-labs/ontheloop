"""A small repository with vendor imports, adapters and lint contracts, for the vendor import check's tests."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import yaml

from tests.fixtures import port_registry

BODY = "\n".join(f"x{i} = {i}" for i in range(25))

PORTS = {
    "ports": [
        {"id": "store", "adapters": [{"id": "s3", "status": "implemented", "location": "src/store/adapter.py"}]},
        {"id": "model", "adapters": [{"id": "litellm", "status": "implemented", "location": "src/llm/"}]},
    ]
}
BOUNDARY: dict[str, Any] = {
    "vendor_families": {"aws": ["boto3", "botocore"], "llm": ["litellm"]},
    "family_adapters": {"aws": ["store.s3"], "llm": ["model.litellm"]},
    "neutral_imports": {"yaml": "parsing"},
}
EDGES = {
    "aws": ["src.store.adapter -> botocore", "scripts.legacy -> boto3"],
    "llm": ["src.llm.backend -> litellm"],
}
FILES = {
    "src/__init__.py": "",
    "src/core.py": "import yaml\n",
    "src/store/__init__.py": "",
    "src/store/adapter.py": "import botocore\n",
    "src/llm/__init__.py": "",
    "src/llm/backend.py": "import litellm\n",
    "scripts/__init__.py": "",
    "scripts/legacy.py": f"import boto3\n{BODY}\n",
}


def linter(
    edges: dict[str, list[str]],
    *,
    roots: str = "src scripts",
    fams: dict | None = None,
    extra: dict | None = None,
    top: str = "",
) -> str:
    out = ["[importlinter]"]
    if roots:
        out.append("root_packages =\n" + "".join(f"    {r}\n" for r in roots.split()).rstrip("\n"))
    out.append("include_external_packages = True" + (f"\n{top}" if top else ""))
    for fam, names in (fams or BOUNDARY["vendor_families"]).items():
        sec = {
            "name": f"vendor-sdk-freeze-{fam}",
            "type": "forbidden",
            "source_modules": "\n" + "".join(f"    {r}\n" for r in roots.split()).rstrip("\n"),
            "forbidden_modules": "\n" + "".join(f"    {n}\n" for n in names).rstrip("\n"),
            "allow_indirect_imports": "True",
            "ignore_imports": "\n    # block\n" + "".join(f"    {e}\n" for e in edges.get(fam, [])).rstrip("\n"),
            **(extra or {}).get(fam, {}),
        }
        out.append(f"\n[importlinter:contract:vendor-sdk-freeze-{fam}]\n" + "\n".join(f"{k} = {v}" for k, v in sec.items()))
    return "\n".join(out) + "\n"


class Repo:
    def __init__(self, path: Path, *, boundary: bool = True) -> None:
        self.path = path
        self.git("init", "-q")
        for rel, text in FILES.items():
            self.write(rel, text)
        self.write(".importlinter", linter(EDGES))
        self.ports(PORTS)
        if boundary:
            self.write("docs/contracts/import-boundary.yaml", yaml.safe_dump(BOUNDARY))
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "base")
        self.base = self.git("rev-parse", "HEAD").stdout.strip()

    def git(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["git", *args], cwd=self.path, capture_output=True, text=True, check=True)

    def write(self, rel: str, text: str) -> None:
        target = self.path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def commit(self) -> None:
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "next")
        self.base = self.git("rev-parse", "HEAD").stdout.strip()

    def linter(self, edges: dict[str, list[str]], **kw: object) -> None:
        self.write(".importlinter", linter(edges, **kw))  # type: ignore[arg-type]

    def boundary(self, **over: object) -> None:
        self.write("docs/contracts/import-boundary.yaml", yaml.safe_dump({**BOUNDARY, **over}))

    def ports(self, doc: dict) -> None:
        suite = {"status": "pending", "owning_item": "rec-1"}
        port_registry.write(self.path, {"ports": [{**port, "conformance_suite": suite} for port in doc["ports"]]})
