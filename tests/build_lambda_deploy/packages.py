"""Stand-in Lambda zips for the update_lambda_functions tests: one content, so one CodeSha256 answers every update."""

from pathlib import Path

from scripts.build_lambda_config import _build_ducklake_function_zip_keys
from scripts.build_lambda_deploy import code_sha256


def make_packages(folder: Path) -> tuple[dict[str, Path], str]:
    """Write every deployable zip name into ``folder``; returns the packages map and the hash Lambda would answer."""
    names = {key.rsplit("/", 1)[-1] for key in _build_ducklake_function_zip_keys().values()} | {"data-pipeline.zip"}
    packages = {name: folder / name for name in sorted(names)}
    for path in packages.values():
        path.write_bytes(b"package")
    return packages, code_sha256(packages["data-pipeline.zip"])
