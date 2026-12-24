import json
from pathlib import Path

import yaml

_ROOT = Path(__file__).resolve().parents[1]


def test_secrets_baseline_was_written_by_the_pinned_scanner() -> None:
    config = yaml.safe_load((_ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    revs = {repo["repo"].rsplit("/", 1)[-1]: repo.get("rev") for repo in config["repos"]}
    baseline = json.loads((_ROOT / ".secrets.baseline").read_text(encoding="utf-8"))
    scanner = revs["detect-secrets"]
    assert scanner == "v1.5.0"
    assert scanner == f"v{baseline['version']}"
    assert revs["pre-commit-hooks"] == "v6.0.0"
