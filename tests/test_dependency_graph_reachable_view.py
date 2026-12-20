"""reachable_import_view parses only the modules reachable from its seeds (rec-6363)."""

from __future__ import annotations

from scripts import dependency_graph as dg


def test_reachable_import_view_parses_only_reachable_modules(tmp_path, monkeypatch):
    pkg = tmp_path / "scripts"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "a.py").write_text("from scripts import b\n")
    (pkg / "b.py").write_text("x = 1\n")
    (pkg / "c.py").write_text("from scripts import d\n")
    (pkg / "d.py").write_text("x = 1\n")
    parsed: list[str] = []
    real = dg._walk_file
    monkeypatch.setattr(dg, "_walk_file", lambda p: parsed.append(p.name) or real(p))
    view = dg.reachable_import_view(tmp_path, ["scripts.a"])
    assert {"a.py", "b.py"} <= set(parsed) and not {"c.py", "d.py"} & set(parsed)
    assert view.has_edge("scripts.a", "scripts.b") and "scripts.d" in view
