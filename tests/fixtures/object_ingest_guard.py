"""The T2.36 c4 object-ingest guard's scanner and its admitted seams (Decisions 84 I-4, 304 cl.5; rec-6084).

Every S3 operation call in a module bundled by a DuckLake manifest is bound to (file, enclosing function); the callers of the
staged-read seam are pinned too. Indirect forms (a bound-method alias, getattr with a constant name) count as calls.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import yaml

OBJECT_READS = frozenset({"get_object", "download_file", "download_fileobj", "select_object_content", "copy_object"})
S3_OPERATIONS = OBJECT_READS | {
    "put_object", "delete_object", "delete_objects", "head_object", "list_objects", "list_objects_v2", "list_object_versions",
    "upload_file", "upload_fileobj", "copy", "create_multipart_upload", "upload_part", "complete_multipart_upload",
    "abort_multipart_upload", "generate_presigned_url", "generate_presigned_post", "put_object_acl", "restore_object",
}  # fmt: skip
SQL_READ = re.compile(r"(read_parquet|read_json|read_csv|read_blob|read_text)", re.IGNORECASE)
SQL_COPY = re.compile(r"\bCOPY\b[^;]*?\bFROM\b", re.DOTALL)

BLOBSTORE = "src/common/ducklake_telemetry_blobstore.py"
STAGED_STORE = "src/common/ducklake_telemetry_staged_store.py"
INGEST_VERB = "src/lambdas/ducklake_telemetry_writer/telemetry_ingest.py"

# (file, enclosing function) -> the S3 operations it may call; anything else in a bundled module fails the guard
ADMITTED: dict[tuple[str, str], frozenset[str]] = {
    (BLOBSTORE, "get_blob"): frozenset({"get_object", "head_object"}),
    (BLOBSTORE, "put_blob"): frozenset({"put_object"}),
    (BLOBSTORE, "count_objects"): frozenset({"list_objects_v2"}),
    (BLOBSTORE, "_exact_key_present"): frozenset({"list_objects_v2"}),
    (BLOBSTORE, "verify"): frozenset({"head_object"}),
    (BLOBSTORE, "grant_put"): frozenset({"generate_presigned_url"}),
    (STAGED_STORE, "_get_staged"): frozenset({"get_object"}),
    (STAGED_STORE, "list_staged"): frozenset({"list_objects_v2"}),
    ("src/common/catalog_dr.py", "run_catalog_dump"): frozenset({"upload_file"}),
    ("src/lambdas/ducklake_maintenance/restore_rehearsal_actions.py", "_step_write_probe"): frozenset({"list_objects_v2"}),
    ("src/lambdas/ducklake_maintenance/restore_rehearsal_actions.py", "_step_teardown_scratch"): frozenset({"delete_objects"}),
}
# seam name -> {(file, enclosing function)} that may call it
CALLERS: dict[str, frozenset[tuple[str, str]]] = {
    "_get_staged": frozenset({(STAGED_STORE, "read_staged"), (STAGED_STORE, "probe_staged")}),
    "read_staged": frozenset({(INGEST_VERB, "ingest_staged_transcripts")}),
    "make_staging_store": frozenset({(INGEST_VERB, "_staged_store")}),
}


def bundled(root: Path, function: str | None = None) -> list[str]:
    """The .py files named by the DuckLake manifests (every ducklake_* function, or just one)."""
    found: set[str] = set()
    pattern = f"ducklake_{function}" if function else "ducklake_*"
    for manifest in sorted((root / "src" / "lambdas").glob(f"{pattern}/manifest.yaml")):
        for include in yaml.safe_load(manifest.read_text(encoding="utf-8"))["includes"]:
            path = root / include
            found.update(p.relative_to(root).as_posix() for p in ([path] if path.suffix == ".py" else path.rglob("*.py")))
    return sorted(found)


def _docstrings(tree: ast.AST) -> set[int]:
    return {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and node.body
        and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant)
    }


class _Walker(ast.NodeVisitor):
    def __init__(self, docstrings: set[int]) -> None:
        self.stack: list[str] = []
        self.docstrings = docstrings
        self.ops: list[tuple[str, str, int]] = []
        self.sql: list[tuple[str, int]] = []
        self.names: list[tuple[str, str, int]] = []

    @property
    def where(self) -> str:
        return self.stack[-1] if self.stack else "<module>"

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    visit_AsyncFunctionDef = visit_FunctionDef  # type: ignore[assignment]

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr in S3_OPERATIONS:
            self.ops.append((node.attr, self.where, node.lineno))
        if node.attr in CALLERS:
            self.names.append((node.attr, self.where, node.lineno))
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if node.id in CALLERS and isinstance(node.ctx, ast.Load):
            self.names.append((node.id, self.where, node.lineno))

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        if isinstance(func, ast.Name) and func.id == "getattr" and len(node.args) >= 2:
            arg = node.args[1]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                if arg.value in S3_OPERATIONS:
                    self.ops.append((arg.value, self.where, node.lineno))
                if arg.value in CALLERS:
                    self.names.append((arg.value, self.where, node.lineno))
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        text = node.value
        if isinstance(text, str) and id(node) not in self.docstrings:
            if (SQL_READ.search(text) and "s3://" in text) or SQL_COPY.search(text) or "ducklake_add_data_files" in text:
                self.sql.append((text[:40], node.lineno))


def scan(root: Path, rel: str) -> _Walker:
    """The S3 operation references ((op, function, line)), SQL object-storage reads and seam-name references in one file."""
    tree = ast.parse((root / rel).read_text(encoding="utf-8"))
    walker = _Walker(_docstrings(tree))
    walker.visit(tree)
    return walker


def violations(root: Path, files: list[str]) -> list[str]:
    """Every S3 reference outside its admitted (file, function), every SQL object read, and every unadmitted seam caller."""
    out: list[str] = []
    for rel in files:
        walked = scan(root, rel)
        for op, function, line in walked.ops:
            if op not in ADMITTED.get((rel, function), frozenset()):
                out.append(f"{rel}:{line} {function} references {op}")
        out.extend(f"{rel}:{line} SQL reads object storage" for _, line in walked.sql)
        for name, function, line in walked.names:
            if (rel, function) not in CALLERS[name] and not (rel == STAGED_STORE and function in (name, "<module>")):
                out.append(f"{rel}:{line} {function} references the seam {name}")
    return out
