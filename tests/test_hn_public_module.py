import json
from pathlib import Path

import flex
from flex.core import open_cell, set_meta
from flex.modules.hn.compile.worker import SCHEMA_DDL, ingest
from flex.modules.specs import discover_install_modules, module_spec_for
from flex.retrieve.presets import PresetLoader, install_presets
from flex.views import install_views, regenerate_views

from through_flexsql import run_preset


def _seed_hn_cell(path: Path):
    db = open_cell(path)
    db.executescript(SCHEMA_DDL)
    threads = [
        (
            {
                "id": "1",
                "title": "SQLite search",
                "content": "SQLite search",
                "author": "pg",
                "score": 42,
                "num_comments": 1,
                "url": "https://news.ycombinator.com/item?id=1",
                "hn_url": "https://example.com/sqlite",
                "created_utc": 1_700_000_000,
            },
            [
                {
                    "id": "2",
                    "content": "Local first retrieval works well with SQLite.",
                    "author": "hnuser",
                    "score": 3,
                    "url": "https://news.ycombinator.com/item?id=2",
                    "story_id": "1",
                    "parent_id": "1",
                    "created_utc": 1_700_000_100,
                }
            ],
        )
    ]
    ingest(threads, db)
    set_meta(db, "cell_type", "hn")
    set_meta(db, "description", "Hacker News public smoke cell")
    set_meta(db, "authors", json.dumps(["hnuser"]))

    module_root = Path(__file__).resolve().parents[1] / "modules" / "hn"
    install_views(db, module_root / "stock" / "views")
    regenerate_views(db)
    install_presets(db, Path(flex.__file__).parent / "retrieve" / "presets" / "general")
    install_presets(db, module_root / "stock" / "presets")
    return db


def test_hn_install_module_is_public_and_discoverable():
    modules = discover_install_modules()

    assert "hn" in modules
    assert modules["hn"]["summary"].startswith("index public Hacker News")

    spec = module_spec_for("hn")
    assert spec is not None
    assert spec["cell_type"] == "hn"
    assert spec["release_posture"] == "public"
    assert spec["refresh_module"] == "flex.modules.hn.compile.refresh"
    assert spec["instructions_from"] == ("hn",)


def test_hn_orient_exposes_views_and_presets(tmp_path):
    db = _seed_hn_cell(tmp_path / "hn.db")
    try:
        result = run_preset(db, "orient")
    finally:
        db.close()

    blocks = {entry["query"]: entry["results"] for entry in result}
    # Instructions live in skills; orient no longer mounts _flex_docs.
    assert "cell_docs" not in blocks
    assert not any(entry.get("error") for entry in result)

    views = {row["view_name"] for row in blocks["views"]}
    assert "chunks" in views
    assert "threads" in views
    surfaces = {row["surface"] for row in blocks["query_surface"]}
    assert {"chunks", "threads", "keyword search", "semantic search"} <= surfaces

    presets = {row["name"] for row in blocks["presets"]}
    assert "orient" in presets
    assert "me" in presets


def test_hn_refresh_dry_run_uses_public_api_without_secrets(tmp_path, monkeypatch):
    from flex.modules.hn.compile import algolia
    from flex.modules.hn.compile.refresh import refresh

    calls = []

    def fake_fetch(endpoint, params):
        calls.append((endpoint, params))
        return {"hits": [], "nbHits": 7}

    monkeypatch.setattr(algolia, "api_fetch", fake_fetch)
    db = open_cell(tmp_path / "hn.db")
    db.executescript(SCHEMA_DDL)
    set_meta(db, "queries", json.dumps(["sqlite"]))
    db.close()

    stats = refresh(str(tmp_path / "hn.db"), dry_run=True, since_days=1)

    assert stats == {"dry_run": True}
    assert calls == [
        (
            "search",
            {
                "query": "sqlite",
                "tags": "story",
                "hitsPerPage": 1,
                "numericFilters": calls[0][1]["numericFilters"],
            },
        )
    ]
