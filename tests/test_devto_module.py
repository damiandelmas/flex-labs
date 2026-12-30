import io
import json
import sqlite3
import sys

import pytest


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


def test_devto_packaged_module_spec_discovered():
    from flex.modules import specs

    specs.discover_module_specs.cache_clear()
    modules = specs.discover_install_modules()

    assert "devto" in modules
    spec = specs.module_spec_for("devto")
    assert spec["cell_type"] == "devto"
    assert spec["auth"] == "none"
    assert spec["views_from"] == ("devto",)
    assert spec["presets_from"] == ("devto",)
    assert spec["instructions_from"] == ("devto",)
    assert spec["refresh_module"] == "flex.modules.devto.compile.refresh"


def test_devto_install_hook_builds_bounded_worker_args(monkeypatch):
    from rich.console import Console

    from flex.modules.devto import install
    from flex.modules.devto.compile import worker

    captured = {}

    def fake_main():
        captured["argv"] = list(sys.argv)

    monkeypatch.setattr(worker, "main", fake_main)
    args = type("Args", (), {
        "name": "devto-small",
        "tags": "python,ai",
        "authors": "alice",
        "since": "7d",
        "limit": 2,
        "comment_limit": 0,
        "no_comments": False,
        "devto_graph": False,
    })()

    console = Console(file=io.StringIO(), force_terminal=False)
    install.run(args, console)

    argv = captured["argv"]
    assert argv[:3] == ["devto-worker", "--cell", "devto-small"]
    assert "--append" in argv
    assert argv[argv.index("--tags") + 1] == "python,ai"
    assert argv[argv.index("--authors") + 1] == "alice"
    assert argv[argv.index("--since") + 1] == "7d"
    assert argv[argv.index("--limit") + 1] == "2"
    assert argv[argv.index("--comment-limit") + 1] == "0"


def test_devto_worker_tiny_scope_registers_query_surface(tmp_path, monkeypatch):
    _isolate_flex_home(tmp_path, monkeypatch)

    from flex.modules.devto.compile import forem_api, worker
    import flex.registry as registry
    from flex.retrieve.presets import PresetLoader

    def fake_pull_articles(tag, after_ts=0, quiet=False, limit=None):
        assert tag == "python"
        assert limit == 1
        return [{
            "id": 101,
            "type": "article",
            "author": "devuser",
            "title": "Tiny Dev.to Article",
            "body": "Body text",
            "content": "Tiny Dev.to Article\n\nBody text",
            "score": 5,
            "num_comments": 3,
            "url": "https://dev.to/devuser/tiny",
            "created_utc": 1_700_000_000,
            "tags": json.dumps(["python"]),
            "reading_time": 4,
        }]

    def fake_pull_comments(*args, **kwargs):
        raise AssertionError("comments should be skipped")

    monkeypatch.setattr(forem_api, "pull_articles", fake_pull_articles)
    monkeypatch.setattr(forem_api, "pull_comments", fake_pull_comments)
    monkeypatch.setattr(forem_api, "pull_articles_by_author", lambda *a, **k: [])
    monkeypatch.setattr(worker, "embed_new", lambda db: 0)

    original_argv = sys.argv
    try:
        sys.argv = [
            "devto-worker",
            "--cell", "devto-test",
            "--tags", "python",
            "--since", "1d",
            "--limit", "1",
            "--comment-limit", "0",
        ]
        worker.main()
    finally:
        sys.argv = original_argv

    cell_path = registry.resolve_cell("devto-test")
    assert cell_path is not None
    conn = sqlite3.connect(cell_path)
    conn.row_factory = sqlite3.Row

    assert conn.execute("SELECT COUNT(*) FROM _raw_chunks").fetchone()[0] == 1
    assert conn.execute(
        "SELECT type FROM sqlite_master WHERE type='view' AND name='chunks'"
    ).fetchone()[0] == "view"
    presets = set(PresetLoader(conn, cell_name="devto-test").list_presets())
    assert {"orient", "scope", "tags", "by-tag", "recent", "me"} <= presets
    assert conn.execute("SELECT COUNT(*) FROM _presets").fetchone()[0] > 0

    scope = json.loads(conn.execute(
        "SELECT value FROM _meta WHERE key='scope'"
    ).fetchone()[0])
    assert scope == {
        "tags": ["python"],
        "authors": [],
        "since_days": 1,
        "tag_limit": 1,
        "comment_limit": 0,
        "include_comments": False,
    }
    chunk = conn.execute(
        "SELECT type, title, author, tags FROM chunks"
    ).fetchone()
    assert dict(chunk) == {
        "type": "article",
        "title": "Tiny Dev.to Article",
        "author": "devuser",
        "tags": json.dumps(["python"]),
    }
    conn.close()

    row = next(c for c in registry.list_cells() if c["name"] == "devto-test")
    assert row["cell_type"] == "devto"
    assert row["lifecycle"] == "refresh"
    assert row["refresh_module"] == "flex.modules.devto.compile.refresh"
    assert row["refresh_interval"] == 21600


def test_devto_refresh_dry_run_uses_stored_scope(tmp_path, monkeypatch):
    _isolate_flex_home(tmp_path, monkeypatch)

    from flex.core import open_cell, set_meta
    from flex.modules.devto.compile import refresh
    from flex.modules.devto.compile.worker import SCHEMA_DDL

    cell_path = tmp_path / ".flex" / "cells" / "devto.db"
    cell_path.parent.mkdir(parents=True)
    db = open_cell(cell_path)
    db.executescript(SCHEMA_DDL)
    set_meta(db, "tags", json.dumps(["python"]))
    set_meta(db, "authors", json.dumps(["alice"]))
    set_meta(db, "tag_limit", "2")
    set_meta(db, "comment_limit", "0")
    set_meta(db, "include_comments", "0")
    db.commit()
    db.close()

    seen = []

    def fake_pull_articles(tag, after_ts=0, quiet=False, limit=None):
        seen.append(("tag", tag, limit))
        return []

    def fake_pull_author(author, after_ts=0, quiet=False, limit=None):
        seen.append(("author", author, limit))
        return []

    monkeypatch.setattr(refresh, "pull_articles", fake_pull_articles)
    monkeypatch.setattr(refresh, "pull_articles_by_author", fake_pull_author)
    monkeypatch.setattr(refresh, "pull_comments", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("comments should not be fetched in dry run")
    ))

    assert refresh.refresh(str(cell_path), dry_run=True) == {"dry_run": True}
    assert seen == [("tag", "python", 2), ("author", "alice", 2)]


def test_devto_refresh_normalizes_legacy_optional_limits(tmp_path, monkeypatch):
    from flex.core import open_cell, set_meta
    from flex.modules.devto.compile import refresh
    from flex.modules.devto.compile.worker import SCHEMA_DDL

    cell_path = tmp_path / "devto.db"
    db = open_cell(cell_path)
    db.executescript(SCHEMA_DDL)
    set_meta(db, "tags", json.dumps(["python"]))
    set_meta(db, "tag_limit", "")
    set_meta(db, "comment_limit", "None")
    set_meta(db, "include_comments", "1")
    db.close()

    seen = []

    def fake_pull_articles(tag, after_ts=0, quiet=False, limit=None):
        seen.append(("articles", tag, limit))
        return [{
            "id": 1,
            "title": "A story",
            "content": "A story body",
            "author": "devuser",
            "num_comments": 1,
            "url": "https://dev.to/devuser/a-story",
            "created_utc": 1_800_000_000,
            "tags": json.dumps(["python"]),
        }]

    def fake_pull_comments(article_id, limit=None):
        seen.append(("comments", article_id, limit))
        return [{
            "content": "Useful comment",
            "author": "commenter",
            "created_utc": 1_800_000_001,
            "url": "https://dev.to/devuser/a-story#comment-1",
        }]

    monkeypatch.setattr(refresh, "pull_articles", fake_pull_articles)
    monkeypatch.setattr(refresh, "pull_articles_by_author", lambda *a, **k: [])
    monkeypatch.setattr(refresh, "pull_comments", fake_pull_comments)
    monkeypatch.setattr(refresh, "embed_new", lambda _db: 0)

    assert refresh.refresh(str(cell_path)) == {
        "sources": 1,
        "chunks": 2,
        "embedded": 0,
    }
    assert seen == [("articles", "python", None), ("comments", 1, None)]

    db = open_cell(cell_path)
    try:
        meta = dict(db.execute(
            "SELECT key, value FROM _meta WHERE key IN ('tag_limit', 'comment_limit')"
        ))
    finally:
        db.close()
    assert meta == {"tag_limit": "", "comment_limit": ""}


def test_devto_optional_integer_metadata_parser_rejects_corruption():
    from flex.modules.devto.compile.refresh import parse_optional_int_metadata

    assert [parse_optional_int_metadata(value, "tag_limit") for value in (
        None, "", "  ", "None", "nOnE", "NULL", "null", "12", 0, -3,
    )] == [None, None, None, None, None, None, None, 12, 0, -3]
    with pytest.raises(ValueError, match="Invalid tag_limit metadata 'twelve'"):
        parse_optional_int_metadata("twelve", "tag_limit")


def test_devto_scheduled_refresh_rotates_persisted_units_and_seeds_cursors(
        tmp_path, monkeypatch):
    from flex.core import open_cell, set_meta, get_meta
    from flex.modules.devto.compile import refresh
    from flex.modules.devto.compile.worker import SCHEMA_DDL

    cell_path = tmp_path / "devto.db"
    db = open_cell(cell_path)
    db.executescript(SCHEMA_DDL)
    set_meta(db, "tags", json.dumps(["python", "ai"]))
    set_meta(db, "authors", json.dumps(["alice"]))
    set_meta(db, "last_pull_ts", "100")
    set_meta(db, "author_cursors", json.dumps({"alice": 80}))
    db.commit()
    db.close()

    seen = []
    monkeypatch.setattr(refresh, "pull_articles", lambda tag, after_ts=0, **_k:
                        seen.append(("tag", tag, after_ts)) or [])
    monkeypatch.setattr(refresh, "pull_articles_by_author", lambda author, after_ts=0, **_k:
                        seen.append(("author", author, after_ts)) or [])

    assert refresh.refresh(str(cell_path), tags=["ignored"], scheduled=True) == {
        "sources": 0, "chunks": 0, "embedded": 0, "refresh_pending": 2,
    }
    assert refresh.refresh(str(cell_path), scheduled=True)["refresh_pending"] == 2
    assert refresh.refresh(str(cell_path), scheduled=True)["refresh_pending"] == 2
    assert seen == [("tag", "python", 100), ("tag", "ai", 100),
                    ("author", "alice", 80)]

    db = open_cell(cell_path)
    try:
        assert get_meta(db, "devto_refresh_next_unit") == "tag:python"
        assert json.loads(get_meta(db, "tag_cursors") or "{}") == {}
        assert json.loads(get_meta(db, "author_cursors") or "{}") == {"alice": 80}
    finally:
        db.close()


def test_devto_scheduled_failure_does_not_advance_cursor_or_pointer(tmp_path, monkeypatch):
    from flex.core import open_cell, set_meta, get_meta
    from flex.modules.devto.compile import refresh
    from flex.modules.devto.compile.worker import SCHEMA_DDL

    cell_path = tmp_path / "devto.db"
    db = open_cell(cell_path)
    db.executescript(SCHEMA_DDL)
    set_meta(db, "tags", json.dumps(["python", "ai"]))
    set_meta(db, "tag_cursors", json.dumps({"python": 20, "ai": 30}))
    set_meta(db, "devto_refresh_next_unit", "tag:ai")
    db.commit()
    db.close()

    def fail(*_args, **_kwargs):
        raise TimeoutError("forem timeout")

    monkeypatch.setattr(refresh, "pull_articles", fail)
    with pytest.raises(TimeoutError, match="forem timeout"):
        refresh.refresh(str(cell_path), scheduled=True)

    db = open_cell(cell_path)
    try:
        assert get_meta(db, "devto_refresh_next_unit") == "tag:ai"
        assert json.loads(get_meta(db, "tag_cursors")) == {"python": 20, "ai": 30}
    finally:
        db.close()


def test_devto_scheduled_cross_scope_dedupes_and_suppresses_graph(tmp_path, monkeypatch):
    from flex.core import open_cell, set_meta, get_meta
    from flex.modules.devto.compile import refresh
    from flex.modules.devto.compile.worker import SCHEMA_DDL
    import subprocess

    cell_path = tmp_path / "devto.db"
    db = open_cell(cell_path)
    db.executescript(SCHEMA_DDL)
    set_meta(db, "tags", json.dumps(["python"]))
    set_meta(db, "authors", json.dumps(["alice"]))
    set_meta(db, "include_comments", "0")
    db.commit()
    db.close()

    article = {
        "id": 9, "title": "Shared story", "content": "story body",
        "author": "alice", "num_comments": 0,
        "url": "https://dev.to/alice/shared", "created_utc": 200,
        "tags": json.dumps(["python"]), "score": 0, "reading_time": 1,
    }
    monkeypatch.setattr(refresh, "pull_articles", lambda *_a, **_k: [article])
    monkeypatch.setattr(refresh, "pull_articles_by_author", lambda *_a, **_k: [article])
    monkeypatch.setattr(refresh, "embed_new", lambda _db: 0)
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_k: pytest.fail("graph ran"))

    first = refresh.refresh(str(cell_path), graph=True, scheduled=True)
    second = refresh.refresh(str(cell_path), graph=True, scheduled=True)
    assert first["refresh_pending"] == second["refresh_pending"] == 1

    db = open_cell(cell_path)
    try:
        assert db.execute("SELECT COUNT(*) FROM _raw_sources").fetchone()[0] == 1
        assert json.loads(get_meta(db, "tag_cursors")) == {"python": 200}
        assert json.loads(get_meta(db, "author_cursors")) == {"alice": 200}
    finally:
        db.close()


def test_devto_scheduled_comment_failure_does_not_advance_state(tmp_path, monkeypatch):
    from flex.core import open_cell, set_meta, get_meta
    from flex.modules.devto.compile import refresh
    from flex.modules.devto.compile.worker import SCHEMA_DDL

    cell_path = tmp_path / "devto.db"
    db = open_cell(cell_path)
    db.executescript(SCHEMA_DDL)
    set_meta(db, "tags", json.dumps(["python", "ai"]))
    db.commit()
    db.close()

    monkeypatch.setattr(refresh, "pull_articles", lambda *_a, **_k: [{
        "id": 1, "num_comments": 1, "created_utc": 200,
    }])
    monkeypatch.setattr(refresh, "pull_comments", lambda *_a, **_k:
                        (_ for _ in ()).throw(RuntimeError("comment failure")))

    with pytest.raises(RuntimeError, match="comment failure"):
        refresh.refresh(str(cell_path), scheduled=True)

    db = open_cell(cell_path)
    try:
        assert get_meta(db, "devto_refresh_next_unit") is None
        assert get_meta(db, "tag_cursors") is None
    finally:
        db.close()


def test_devto_scheduled_ingest_failure_does_not_advance_state(tmp_path, monkeypatch):
    from flex.core import open_cell, set_meta, get_meta
    from flex.modules.devto.compile import refresh
    from flex.modules.devto.compile.worker import SCHEMA_DDL

    cell_path = tmp_path / "devto.db"
    db = open_cell(cell_path)
    db.executescript(SCHEMA_DDL)
    set_meta(db, "tags", json.dumps(["python", "ai"]))
    set_meta(db, "tag_cursors", json.dumps({"python": 10}))
    set_meta(db, "devto_refresh_next_unit", "tag:python")
    db.commit()
    db.close()

    monkeypatch.setattr(refresh, "pull_articles", lambda *_a, **_k: [{
        "id": 1, "created_utc": 200,
    }])
    monkeypatch.setattr(refresh, "ingest", lambda *_a, **_k:
                        (_ for _ in ()).throw(RuntimeError("ingest failure")))

    with pytest.raises(RuntimeError, match="ingest failure"):
        refresh.refresh(str(cell_path), scheduled=True)

    db = open_cell(cell_path)
    try:
        assert get_meta(db, "devto_refresh_next_unit") == "tag:python"
        assert json.loads(get_meta(db, "tag_cursors")) == {"python": 10}
    finally:
        db.close()


def test_devto_manual_graph_failure_does_not_advance_cursor(tmp_path, monkeypatch):
    from flex.core import open_cell, set_meta, get_meta
    from flex.modules.devto.compile import refresh
    from flex.modules.devto.compile.worker import SCHEMA_DDL
    import subprocess

    cell_path = tmp_path / "devto.db"
    db = open_cell(cell_path)
    db.executescript(SCHEMA_DDL)
    set_meta(db, "tags", json.dumps(["python"]))
    set_meta(db, "last_pull_ts", "10")
    db.commit()
    db.close()

    monkeypatch.setattr(refresh, "pull_articles", lambda *_a, **_k: [{
        "id": 1, "title": "Story", "content": "body", "author": "dev",
        "num_comments": 0, "url": "https://dev.to/dev/story", "created_utc": 200,
        "tags": "[]", "score": 0, "reading_time": 1,
    }])
    monkeypatch.setattr(refresh, "embed_new", lambda _db: 0)
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_k:
                        (_ for _ in ()).throw(RuntimeError("graph failure")))

    with pytest.raises(RuntimeError, match="graph failure"):
        refresh.refresh(str(cell_path), graph=True)

    db = open_cell(cell_path)
    try:
        # worker.ingest commits inserted content itself, but authoritative
        # refresh metadata is intentionally withheld until graph success.
        assert db.execute("SELECT COUNT(*) FROM _raw_sources").fetchone()[0] == 1
        assert get_meta(db, "last_pull_ts") == "10"
        assert get_meta(db, "tag_cursors") is None
    finally:
        db.close()


def test_devto_scheduled_recovers_stale_pointer_after_reopen(tmp_path, monkeypatch):
    from flex.core import open_cell, set_meta, get_meta
    from flex.modules.devto.compile import refresh
    from flex.modules.devto.compile.worker import SCHEMA_DDL

    cell_path = tmp_path / "devto.db"
    db = open_cell(cell_path)
    db.executescript(SCHEMA_DDL)
    set_meta(db, "tags", json.dumps(["python", "ai"]))
    set_meta(db, "devto_refresh_next_unit", "tag:removed")
    db.commit()
    db.close()

    seen = []
    monkeypatch.setattr(refresh, "pull_articles", lambda tag, **_k:
                        seen.append(tag) or [])
    assert refresh.refresh(str(cell_path), scheduled=True)["refresh_pending"] == 1
    assert seen == ["python"]

    db = open_cell(cell_path)
    try:
        assert get_meta(db, "devto_refresh_next_unit") == "tag:ai"
    finally:
        db.close()
