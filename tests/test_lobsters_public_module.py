import sqlite3
from pathlib import Path

import flex

from through_flexsql import run_preset


def test_lobsters_module_spec_and_assets():
    from flex.modules import specs

    specs.discover_module_specs.cache_clear()
    spec = specs.module_spec_for("lobsters")

    assert spec is not None
    assert spec["cell_type"] == "lobsters"
    assert spec["refresh_module"] == "flex.modules.lobsters.compile.refresh"
    assert spec["views_from"] == ("lobsters",)
    assert spec["presets_from"] == ("lobsters",)
    assert spec["instructions_from"] == ("lobsters",)
    assert specs.stock_subdirs("lobsters", "views_from", "views")
    assert specs.stock_subdirs("lobsters", "presets_from", "presets")


def test_lobsters_pull_limit_bounds_detail_fetch(monkeypatch):
    from flex.modules.lobsters.compile import lobsters_api

    stories = [
        {
            "id": "aaa",
            "created_utc": 100,
            "num_comments": 1,
            "title": "first",
            "content": "first",
        },
        {
            "id": "bbb",
            "created_utc": 99,
            "num_comments": 1,
            "title": "second",
            "content": "second",
        },
    ]
    fetched = []

    monkeypatch.setattr(lobsters_api, "pull_tag_feed", lambda tag, quiet=False: stories)
    monkeypatch.setattr(lobsters_api, "pull_newest", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("newest should be skipped")))
    monkeypatch.setattr(lobsters_api.time, "sleep", lambda seconds: None)

    def fake_details(short_id, quiet=False):
        fetched.append(short_id)
        return {"comments": [{"id": "c1", "content": "comment"}]}

    monkeypatch.setattr(lobsters_api, "pull_story_details", fake_details)

    result = lobsters_api.pull_stories_with_comments(
        tags=["python"],
        pages=3,
        limit=1,
        quiet=True,
    )

    assert [story["id"] for story in result] == ["aaa"]
    assert fetched == ["aaa"]
    assert result[0]["comments"] == [{"id": "c1", "content": "comment"}]


def test_lobsters_presets_and_orient_docs(tmp_path):
    from flex.core import set_meta
    from flex.modules.lobsters.compile.worker import SCHEMA_DDL, ingest
    from flex.retrieve.presets import PresetLoader, install_presets
    from flex.views import install_views, regenerate_views

    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA_DDL)

    ingest(
        [
            (
                {
                    "id": "abc123",
                    "title": "Python SQLite notes",
                    "author": "alice",
                    "score": 42,
                    "num_comments": 1,
                    "url": "https://lobste.rs/s/abc123/python_sqlite_notes",
                    "story_url": "https://example.test/python-sqlite",
                    "created_utc": 1_800_000_000,
                    "tags": ["python", "databases"],
                    "content": "Python SQLite notes",
                },
                [
                    {
                        "content": "A useful sqlite comment",
                        "author": "bob",
                        "score": 7,
                        "created_utc": 1_800_000_001,
                        "depth": 1,
                        "parent_id": "",
                        "url": "https://lobste.rs/s/abc123#c_test",
                    }
                ],
            )
        ],
        db,
    )
    set_meta(db, "cell_type", "lobsters")
    set_meta(db, "description", "Test Lobsters cell")

    root = Path(__file__).resolve().parents[1] / "modules" / "lobsters"
    install_views(db, root / "stock" / "views")
    regenerate_views(db)
    install_presets(db, Path(flex.__file__).parent / "retrieve" / "presets" / "general")
    install_presets(db, root / "stock" / "presets")

    loader = PresetLoader(db)
    assert {"orient", "recent", "tag", "top"}.issubset(set(loader.list_presets()))

    recent = run_preset(db, "recent", {"days": 36500, "limit": 10})
    assert recent[0]["title"] == "Python SQLite notes"

    tagged = run_preset(db, "tag", {"tag": "python", "days": 36500, "limit": 10})
    assert tagged[0]["thread_tags"] == '["python", "databases"]'

    orient = run_preset(db, "orient")
    assert all("error" not in block for block in orient)
    # Instructions live in skills; orient no longer mounts _flex_docs.
    assert not any(block["query"] == "cell_docs" for block in orient)

    db.close()


def test_lobsters_schema_heals_sdk_shaped_source_table():
    from flex.modules.lobsters.compile.worker import ensure_lobsters_schema, ingest

    db = sqlite3.connect(":memory:")
    db.execute(
        "CREATE TABLE _raw_sources (source_id TEXT PRIMARY KEY, title TEXT, "
        "embedding BLOB, timestamp INTEGER)"
    )
    added = ensure_lobsters_schema(db)
    assert {
        "source", "file_date", "author", "score", "num_comments",
        "url", "tags", "story_url",
    } == set(added)

    ingest([({"id": "new", "title": "A story", "created_utc": 1_800_000_000}, [])], db)
    assert db.execute(
        "SELECT source_id,title,file_date FROM _raw_sources WHERE source_id='lob_new'"
    ).fetchone() == ("lob_new", "A story", "270115")


def test_lobsters_schema_migrates_legacy_edges_before_ingest():
    from flex.modules.lobsters.compile.worker import ensure_lobsters_schema, ingest

    db = sqlite3.connect(":memory:")
    db.execute(
        "CREATE TABLE _raw_sources (source_id TEXT PRIMARY KEY, title TEXT, "
        "embedding BLOB, timestamp INTEGER)"
    )
    db.execute("CREATE TABLE _edges_source (chunk_id TEXT, source_id TEXT)")
    db.execute(
        "INSERT INTO _edges_source (chunk_id, source_id) VALUES ('legacy:0', 'legacy')"
    )
    db.execute(
        "INSERT INTO _edges_source (chunk_id, source_id) VALUES ('legacy:0', 'legacy')"
    )
    db.execute(
        "INSERT INTO _edges_source (chunk_id, source_id) VALUES ('legacy:1', 'other')"
    )

    ensure_lobsters_schema(db)
    assert ensure_lobsters_schema(db) == []

    columns = {
        row[1]: (row[2], row[4])
        for row in db.execute("PRAGMA table_info(_edges_source)")
    }
    assert columns == {
        "chunk_id": ("TEXT", None),
        "source_id": ("TEXT", None),
        "source_type": ("TEXT", "'lobsters'"),
        "position": ("INTEGER", None),
    }
    assert db.execute(
        "SELECT source_type, position FROM _edges_source WHERE chunk_id='legacy:0'"
    ).fetchone() == ("lobsters", None)
    assert db.execute(
        "SELECT chunk_id, source_id FROM _edges_source "
        "WHERE source_id IN ('legacy', 'other') ORDER BY chunk_id"
    ).fetchall() == [("legacy:0", "legacy"), ("legacy:1", "other")]

    story = {
        "id": "new",
        "title": "A story",
        "content": "Story body",
        "author": "author",
        "score": 5,
        "num_comments": 1,
        "url": "https://lobste.rs/s/new",
        "story_url": "https://lobste.rs/s/new",
        "created_utc": 1_800_000_000,
        "tags": ["python"],
    }
    comment = {
        "content": "A comment",
        "author": "commenter",
        "score": 1,
        "url": "https://lobste.rs/s/new#c_comment",
        "created_utc": 1_800_000_001,
        "depth": 0,
        "parent_id": "",
    }
    assert ingest([(story, [comment])], db) == (1, 2)
    assert ingest([(story, [comment])], db) == (1, 2)
    assert db.execute(
        "SELECT chunk_id, source_id, source_type, position FROM _edges_source "
        "WHERE source_id='lob_new' ORDER BY position"
    ).fetchall() == [
        ("lob_new:0", "lob_new", "lobsters", 0),
        ("lob_new:1", "lob_new", "lobsters", 1),
    ]
