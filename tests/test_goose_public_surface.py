"""Public-surface checks for the Goose module."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from flex.modules.claude_code import ENRICHMENT_STUBS
from flex.modules.claude_code.compile.worker import _ensure_content_tables, _ensure_core_tables
from flex.modules.goose import install as goose_install
from flex.modules.goose import refresh as goose_refresh
from flex.modules.goose.compile.worker import transpile


pytestmark = pytest.mark.unit


def _init_cell(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    _ensure_core_tables(conn)
    _ensure_content_tables(conn)
    for ddl in ENRICHMENT_STUBS:
        conn.execute(ddl)
    conn.commit()
    return conn


def _fixture_goose_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.execute(
        """
        CREATE TABLE sessions (
            id TEXT PRIMARY KEY,
            name TEXT,
            description TEXT,
            session_type TEXT,
            working_dir TEXT,
            created_at TEXT,
            updated_at TEXT,
            provider_name TEXT,
            model_config_json TEXT,
            goose_mode TEXT,
            thread_id TEXT,
            total_tokens INTEGER,
            input_tokens INTEGER,
            output_tokens INTEGER,
            accumulated_total_tokens INTEGER,
            accumulated_input_tokens INTEGER,
            accumulated_output_tokens INTEGER,
            recipe_json TEXT,
            user_recipe_values_json TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE messages (
            id INTEGER PRIMARY KEY,
            session_id TEXT NOT NULL,
            role TEXT,
            content_json TEXT,
            created_timestamp INTEGER,
            message_id TEXT
        )
        """
    )
    conn.execute(
        """
        INSERT INTO sessions (
            id, name, description, session_type, working_dir, created_at,
            updated_at, provider_name, model_config_json, goose_mode,
            thread_id, total_tokens, input_tokens, output_tokens,
            accumulated_total_tokens, accumulated_input_tokens,
            accumulated_output_tokens, recipe_json, user_recipe_values_json
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "goose-fixture-1",
            "Fixture Session",
            "Public fixture",
            "User",
            "/tmp/goose-fixture",
            "2026-05-27T15:00:00Z",
            "2026-05-27T15:01:00Z",
            "codex-acp",
            json.dumps({"model": "gpt-test"}),
            "auto",
            "thread-1",
            30,
            10,
            20,
            30,
            10,
            20,
            None,
            None,
        ),
    )
    conn.execute(
        """
        INSERT INTO messages
            (id, session_id, role, content_json, created_timestamp, message_id)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            1,
            "goose-fixture-1",
            "user",
            json.dumps([{"type": "text", "text": "Find the app file and inspect it."}]),
            1_779_900_000,
            "msg-1",
        ),
    )
    conn.execute(
        """
        INSERT INTO messages
            (id, session_id, role, content_json, created_timestamp, message_id)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            2,
            "goose-fixture-1",
            "assistant",
            json.dumps(
                [
                    {
                        "type": "toolRequest",
                        "id": "tool-1",
                        "_meta": {"goose_extension": "developer"},
                        "toolCall": {
                            "value": {
                                "name": "view",
                                "arguments": {"path": "/tmp/goose-fixture/app.py"},
                            }
                        },
                    },
                    {
                        "type": "toolResponse",
                        "id": "tool-1",
                        "toolResult": {
                            "value": "def app():\n    return 'fixture public goose body'\n"
                            + "# enough content for file-body capture\n" * 3
                        },
                    },
                ]
            ),
            1_779_900_010,
            "msg-2",
        ),
    )
    conn.commit()
    conn.close()


def test_goose_public_module_surface():
    module_root = Path(goose_install.__file__).resolve().parent

    assert (module_root / "README.md").is_file()
    assert (module_root / "stock" / "instructions.md").is_file()
    assert goose_install.MODULE["instructions_from"] == ("goose", "claude_code")


def test_goose_fixture_transpile_preserves_queryable_sidecar(tmp_path: Path):
    source = tmp_path / "sessions.db"
    cell = tmp_path / "goose.db"
    _fixture_goose_db(source)
    conn = _init_cell(cell)

    stats = transpile(source, conn)

    assert stats["sessions"] == 1
    assert stats["chunks"] == 2
    assert conn.execute("SELECT COUNT(*) FROM _types_goose_session").fetchone()[0] == 1
    sidecar = conn.execute(
        """
        SELECT provider_name, goose_mode, model_config_json
        FROM _types_goose_session
        WHERE source_id = 'goose-fixture-1'
        """
    ).fetchone()
    assert sidecar["provider_name"] == "codex-acp"
    assert sidecar["goose_mode"] == "auto"
    assert json.loads(sidecar["model_config_json"]) == {"model": "gpt-test"}
    assert conn.execute(
        "SELECT DISTINCT source_type FROM _edges_source WHERE source_id = 'goose-fixture-1'"
    ).fetchone()[0] == "goose"
    assert conn.execute("SELECT COUNT(*) FROM _types_file_body").fetchone()[0] >= 1
    conn.close()


def test_goose_refresh_uses_fixture_copy_without_live_mutation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    source = tmp_path / "sessions.db"
    cell = tmp_path / "goose.db"
    _fixture_goose_db(source)

    conn = _init_cell(cell)
    conn.execute(
        "INSERT OR REPLACE INTO _meta (key, value) VALUES ('goose_db_path', ?)",
        (str(source),),
    )
    conn.execute(
        "INSERT OR REPLACE INTO _meta (key, value) VALUES ('goose_db_size', '0')"
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(goose_refresh, "_batch_embed_chunks", lambda *_args, **_kwargs: 0)
    monkeypatch.setattr(goose_refresh, "run_enrichment", lambda *_args, **_kwargs: (0, []))

    dry = goose_refresh.refresh(str(cell), dry_run=True)
    first = goose_refresh.refresh(str(cell))
    second = goose_refresh.refresh(str(cell), dry_run=True)

    assert dry == {"dry_run": True, "needs_resync": True}
    assert first == {"sources": 1, "chunks": 2}
    # The test embedder deliberately writes nothing, so structural freshness
    # is current while semantic debt correctly remains scheduled.
    assert second == {"dry_run": True, "needs_resync": True}

    conn = sqlite3.connect(cell)
    rows = dict(conn.execute("SELECT key, value FROM _meta").fetchall())
    assert rows["goose_db_path"] == str(source)
    assert rows["goose_db_size"] == str(source.stat().st_size)
    assert conn.execute(
        "SELECT provider_name FROM _types_goose_session WHERE source_id = 'goose-fixture-1'"
    ).fetchone()[0] == "codex-acp"
    conn.close()


def test_goose_event_publishes_structure_before_vectors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    from flex.modules import engines
    import flex.registry as registry

    source = tmp_path / "sessions.db"
    source_wal = Path(f"{source}-wal")
    cell_path = tmp_path / "goose.db"
    _fixture_goose_db(source)
    source_wal.touch()

    conn = _init_cell(cell_path)
    conn.execute(
        "INSERT OR REPLACE INTO _meta (key, value) VALUES ('goose_db_path', ?)",
        (str(source),),
    )
    conn.commit()
    conn.close()

    cell = {
        "name": "goose-test",
        "path": str(cell_path),
        "cell_type": "goose",
        "lifecycle": "watch",
        "active": 1,
        "refresh_pending": 0,
        "reconciliation_required": 0,
    }
    committed = []
    monkeypatch.setattr(registry, "list_cells", lambda: [cell])
    monkeypatch.setattr(registry, "mark_refresh_started", lambda *_a, **_k: None)
    monkeypatch.setattr(registry, "mark_refresh_failed", lambda *_a, **_k: None)
    monkeypatch.setattr(
        registry,
        "mark_refresh_committed",
        lambda name, **kwargs: committed.append((name, kwargs)),
    )
    monkeypatch.setattr(
        goose_refresh,
        "_batch_embed_chunks",
        lambda *_a, **_k: pytest.fail("event publication must not embed inline"),
    )

    stats = engines.drain_corpus_paths(
        [SimpleNamespace(
            cell_name="goose-test",
            source_path=source_wal,
            observed_at=1.0,
        )],
        semantic_allowed=False,
    )

    assert stats == {"indexed": 2, "skipped": 0, "failed": 0, "deferred": [], "failed_events": []}
    conn = sqlite3.connect(cell_path)
    assert conn.execute(
        "SELECT COUNT(*) FROM _raw_chunks WHERE embedding IS NULL"
    ).fetchone() == (3,)
    assert conn.execute(
        "SELECT COUNT(*) FROM chunks_fts WHERE chunks_fts MATCH 'Find'"
    ).fetchone() == (1,)
    assert conn.execute(
        "SELECT COUNT(*) FROM _edges_source WHERE source_id='goose-fixture-1'"
    ).fetchone() == (3,)
    assert conn.execute(
        "SELECT value FROM _meta WHERE key='goose_source_signature'"
    ).fetchone() is not None
    conn.close()
    assert committed and committed[-1][0] == "goose-test"


def test_goose_semantic_debt_converges_without_source_drift(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    source = tmp_path / "sessions.db"
    cell_path = tmp_path / "goose.db"
    _fixture_goose_db(source)
    conn = _init_cell(cell_path)
    conn.execute(
        "INSERT OR REPLACE INTO _meta (key, value) VALUES ('goose_db_path', ?)",
        (str(source),),
    )
    conn.commit()
    goose_refresh.sync_source_path(conn, source)
    conn.close()

    monkeypatch.setattr(
        goose_refresh,
        "transpile",
        lambda *_a, **_k: pytest.fail("unchanged source must not transpile again"),
    )

    def embed_pending(conn, **_kwargs):
        pending = conn.execute(
            "SELECT COUNT(*) FROM _raw_chunks WHERE embedding IS NULL"
        ).fetchone()[0]
        conn.execute(
            "UPDATE _raw_chunks SET embedding=? WHERE embedding IS NULL",
            (b"vector",),
        )
        conn.commit()
        return pending

    monkeypatch.setattr(goose_refresh, "_batch_embed_chunks", embed_pending)
    monkeypatch.setattr(goose_refresh, "run_enrichment", lambda *_a, **_k: (0, []))

    assert goose_refresh.refresh(str(cell_path), dry_run=True) == {
        "dry_run": True,
        "needs_resync": True,
    }
    assert goose_refresh.refresh(str(cell_path)) == {
        "sources": 0,
        "chunks": 0,
        "embedded": 3,
    }
    assert goose_refresh.refresh(str(cell_path), dry_run=True) == {
        "dry_run": True,
        "needs_resync": False,
    }


def test_goose_structural_sync_heals_legacy_shared_content_schema(tmp_path: Path):
    source = tmp_path / "sessions.db"
    cell_path = tmp_path / "goose.db"
    _fixture_goose_db(source)
    conn = _init_cell(cell_path)
    conn.execute("DROP TABLE _edges_raw_content")
    conn.execute(
        "CREATE TABLE _edges_raw_content ("
        "chunk_id TEXT NOT NULL, content_hash TEXT NOT NULL, "
        "PRIMARY KEY (chunk_id, content_hash))"
    )
    conn.execute(
        "INSERT OR REPLACE INTO _meta (key, value) VALUES ('goose_db_path', ?)",
        (str(source),),
    )
    conn.commit()

    assert goose_refresh.sync_source_path(conn, source) >= 1

    columns = {
        row[1] for row in conn.execute("PRAGMA table_info(_edges_raw_content)")
    }
    assert {"ordinal", "role"} <= columns
    assert conn.execute("SELECT COUNT(*) FROM _edges_raw_content").fetchone()[0] > 0
    conn.close()
