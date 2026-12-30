"""Public arXiv module install and refresh contract tests."""

from __future__ import annotations

import sqlite3
from io import StringIO
from argparse import Namespace

import pytest

from through_flexsql import run_preset


pytestmark = pytest.mark.unit


def _paper(arxiv_id: str = "2601.00001", ts: int = 1767225600) -> dict:
    return {
        "id": arxiv_id,
        "arxiv_id": arxiv_id,
        "arxiv_id_base": arxiv_id,
        "title": "Tiny Public Module Test Paper",
        "abstract": "A small abstract about retrieval augmented generation.",
        "authors": ["Ada Example"],
        "authors_str": "Ada Example",
        "primary_category": "cs.IR",
        "categories": ["cs.IR"],
        "categories_str": "cs.IR",
        "published": "2026-01-01T00:00:00Z",
        "updated": "2026-01-01T00:00:00Z",
        "created_utc": ts,
        "pdf_url": f"https://arxiv.org/pdf/{arxiv_id}",
        "abs_url": f"https://arxiv.org/abs/{arxiv_id}",
        "comment": "",
        "journal_ref": "",
        "doi": "",
    }


def _isolate_flex_home(tmp_path, monkeypatch):
    import flex.registry as registry
    from flex.modules import specs

    flex_home = tmp_path / ".flex"
    monkeypatch.setenv("FLEX_HOME", str(flex_home))
    monkeypatch.setattr(registry, "FLEX_HOME", flex_home)
    monkeypatch.setattr(registry, "CELLS_DIR", flex_home / "cells")
    monkeypatch.setattr(registry, "REGISTRY_DB", flex_home / "registry.db")
    specs.discover_module_specs.cache_clear()
    return flex_home


def test_arxiv_packaged_module_spec_is_public_refreshable(monkeypatch, tmp_path):
    _isolate_flex_home(tmp_path, monkeypatch)

    from flex.modules import specs

    modules = specs.discover_install_modules()
    assert "arxiv" in modules
    assert modules["arxiv"]["source"] == "external"

    spec = specs.module_spec_for("arxiv")
    assert spec["auth"] == "none required"
    assert spec["release_posture"] == "public"
    assert spec["refresh_module"] == "flex.modules.arxiv.compile.refresh"
    assert specs.stock_subdirs("arxiv", "views_from", "views")
    assert specs.stock_subdirs("arxiv", "presets_from", "presets")


def test_arxiv_install_builds_queryable_refreshable_cell(monkeypatch, tmp_path):
    flex_home = _isolate_flex_home(tmp_path, monkeypatch)

    from flex.modules.arxiv import install
    from flex.modules.arxiv.compile import arxiv_api, worker
    from flex.registry import list_cells, resolve_cell
    from flex.retrieve.presets import PresetLoader
    from rich.console import Console

    calls = []

    def fake_pull(query, after_ts=0, max_total=500, **kwargs):
        calls.append({"query": query, "after_ts": after_ts, "max_total": max_total})
        return [_paper()]

    monkeypatch.setattr(arxiv_api, "pull_papers", fake_pull)
    monkeypatch.setattr(worker, "embed_new", lambda db: db.execute(
        "SELECT COUNT(*) FROM _raw_chunks"
    ).fetchone()[0])

    args = Namespace(
        arxiv_query="all:test",
        arxiv_ids=None,
        arxiv_max_papers=1,
        arxiv_cell="arxiv-test",
        arxiv_with_source=False,
    )
    install.run(args, Console(file=StringIO()))

    assert calls == [{"query": "all:test", "after_ts": 0, "max_total": 1}]
    cell_path = resolve_cell("arxiv-test")
    assert cell_path == flex_home / "cells" / "arxiv-test.db"

    cells = {c["name"]: c for c in list_cells()}
    row = cells["arxiv-test"]
    assert row["cell_type"] == "arxiv"
    assert row["lifecycle"] == "refresh"
    assert row["refresh_interval"] == worker.DEFAULT_REFRESH_INTERVAL
    assert row["refresh_module"] == worker.REFRESH_MODULE
    assert row["unlisted"] == 0

    db = sqlite3.connect(cell_path)
    db.row_factory = sqlite3.Row
    views = {r[0] for r in db.execute(
        "SELECT name FROM sqlite_master WHERE type = 'view'"
    )}
    presets = set(PresetLoader(db, cell_name="arxiv-test").list_presets())
    assert {"papers", "sources", "chunks"}.issubset(views)
    assert {"orient", "landscape"}.issubset(presets)
    assert db.execute("SELECT COUNT(*) FROM _presets").fetchone()[0] > 0
    assert db.execute("SELECT COUNT(*) FROM papers").fetchone()[0] == 1

    orient = run_preset(db, "orient")
    names = {block["query"] for block in orient}
    assert {"about", "query_surface", "presets"}.issubset(names)
    # Instructions live in skills; orient no longer mounts _flex_docs.
    assert "cell_docs" not in names
    assert not any(block.get("error") for block in orient)
    db.close()


def test_arxiv_refresh_dry_run_uses_safe_default_limit(monkeypatch, tmp_path):
    _isolate_flex_home(tmp_path, monkeypatch)

    from flex.modules.arxiv.compile import arxiv_api, refresh, worker

    monkeypatch.setattr(arxiv_api, "pull_papers", lambda *args, **kwargs: [_paper("2601.00002")])
    monkeypatch.setattr(worker, "embed_new", lambda db: db.execute(
        "SELECT COUNT(*) FROM _raw_chunks"
    ).fetchone()[0])
    cell_path = worker.build_cell(
        cell="arxiv-refresh-test",
        queries=["all:test"],
        max_papers=1,
    )

    calls = []

    def fake_refresh_pull(query, after_ts=0, max_total=500, **kwargs):
        calls.append({"query": query, "after_ts": after_ts, "max_total": max_total})
        return [_paper("2601.00003", ts=1767312000)]

    monkeypatch.setattr(arxiv_api, "pull_papers", fake_refresh_pull)

    stats = refresh.refresh(str(cell_path), dry_run=True)

    assert stats == {"dry_run": True, "papers": 1}
    assert calls == [{
        "query": "all:test",
        "after_ts": 1767225600,
        "max_total": refresh.DEFAULT_REFRESH_MAX_PAPERS,
    }]
