"""Goose SOMA bridge tests."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from flex.modules.claude_code import ENRICHMENT_STUBS
from flex.modules.claude_code.compile.worker import _ensure_content_tables, _ensure_core_tables
from flex.modules.goose import refresh as goose_refresh
from flex.modules.goose.compile import worker as goose_worker
from flex.modules.goose.compile.worker import _sync_session
from flex.modules.soma.compile import ensure_tables as ensure_soma_tables


pytestmark = pytest.mark.unit


def _cell(tmp_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(tmp_path / "goose-soma.db")
    conn.row_factory = sqlite3.Row
    _ensure_core_tables(conn)
    _ensure_content_tables(conn)
    for ddl in ENRICHMENT_STUBS:
        conn.execute(ddl)
    ensure_soma_tables(conn)
    return conn


def test_goose_tool_ops_call_shared_soma_bridge(tmp_path: Path, monkeypatch):
    target = tmp_path / "src" / "app.py"
    target.parent.mkdir()
    target.write_text("print('hi')\n", encoding="utf-8")
    session_id = "goose-session-1"
    session = {
        "id": session_id,
        "working_dir": str(tmp_path),
        "name": "fixture",
        "recipe_json": None,
        "user_recipe_values_json": None,
        "created_at": "2026-04-27T12:00:00Z",
    }
    messages = [
        {
            "id": 1,
            "role": "assistant",
            "created_timestamp": 1_777_355_800,
            "message_id": "msg-1",
            "content_json": json.dumps(
                [
                    {
                        "type": "toolRequest",
                        "id": "tool-1",
                        "_meta": {"goose_extension": "developer"},
                        "toolCall": {
                            "value": {
                                "name": "view",
                                "arguments": {"path": str(target)},
                            }
                        },
                    }
                ]
            ),
        }
    ]
    seen: list[dict] = []

    def fake_soma(conn: sqlite3.Connection, op: dict) -> bool:
        seen.append(op)
        conn.execute(
            "INSERT OR IGNORE INTO _edges_file_identity (chunk_id, file_uuid) VALUES (?, ?)",
            (op["chunk_id"], "file-goose"),
        )
        return True

    monkeypatch.setattr(goose_worker, "soma_enrich_operation", fake_soma)
    conn = _cell(tmp_path)

    inserted = _sync_session(session, messages, conn, {session_id})

    assert inserted == 1
    assert conn.execute(
        "SELECT DISTINCT source_type FROM _edges_source WHERE source_id = ?",
        (session_id,),
    ).fetchone()[0] == "goose"
    assert seen == [
        {
            "chunk_id": f"{session_id}_1",
            "tool_name": "Read",
            "target_file": str(target),
            "cwd": str(tmp_path),
            "source_id": session_id,
        }
    ]
    assert conn.execute("SELECT COUNT(*) FROM _edges_file_identity").fetchone()[0] == 1


def test_goose_refresh_uses_recorded_source_path(tmp_path: Path, monkeypatch):
    cell_path = tmp_path / "goose-cell.db"
    source = tmp_path / "custom-goose" / "sessions.db"
    source.parent.mkdir()
    source.write_bytes(b"goose-session-data")

    conn = sqlite3.connect(cell_path)
    conn.execute("CREATE TABLE _meta (key TEXT PRIMARY KEY, value TEXT)")
    conn.execute(
        "INSERT INTO _meta (key, value) VALUES ('goose_db_path', ?)",
        (str(source),),
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(
        goose_refresh,
        "transpile",
        lambda *_args, **_kwargs: {"sessions": 1, "chunks": 0},
    )
    monkeypatch.setattr(goose_refresh, "_batch_embed_chunks", lambda *_args, **_kwargs: 0)
    monkeypatch.setattr(goose_refresh, "run_enrichment", lambda *_args, **_kwargs: (0, []))

    dry = goose_refresh.refresh(str(cell_path), dry_run=True)
    first = goose_refresh.refresh(str(cell_path))
    second = goose_refresh.refresh(str(cell_path))

    assert dry == {"dry_run": True, "needs_resync": True}
    assert first == {"sources": 1, "chunks": 0}
    assert second == {"chunks": 0, "sources": 0, "skipped": "size unchanged"}

    conn = sqlite3.connect(cell_path)
    rows = dict(conn.execute("SELECT key, value FROM _meta").fetchall())
    conn.close()
    assert rows["goose_db_path"] == str(source)
    assert rows["goose_db_size"] == str(source.stat().st_size)
