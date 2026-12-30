"""DeepSeek Harness provider projection tests."""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

from flex.modules.claude_code import ENRICHMENT_STUBS
from flex.modules.claude_code.compile.worker import _ensure_content_tables, _ensure_core_tables
from flex.modules.deepseek import install as deepseek_install
from flex.modules.deepseek.compile.worker import (
    ensure_deepseek_tables,
    transpile,
)


pytestmark = pytest.mark.unit


def _cell(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    _ensure_core_tables(conn)
    _ensure_content_tables(conn)
    for ddl in ENRICHMENT_STUBS:
        conn.execute(ddl)
    ensure_deepseek_tables(conn)
    return conn


def _write_session(root: Path, *, compressed: bool = False) -> Path:
    session_dir = root / "--workspace--" / "session-deepseek-fixture"
    session_dir.mkdir(parents=True)
    events = [
        {
            "type": "session",
            "version": 0,
            "id": "session-deepseek-fixture",
            "createdAt": 1_787_000_000_000,
            "cwd": "/repo",
            "delegationDepth": 0,
            "agentPreset": "standard",
        },
        {
            "type": "request/header",
            "seq": 1,
            "time": 1_787_000_000_100,
            "data": {
                "header": {
                    "config": {
                        "provider": "deepseek-official",
                        "model": "deepseek-v4-flash",
                        "reasoningEffort": "high",
                        "maxTokens": 1000,
                    },
                    "system": "You are a coding agent.",
                }
            },
        },
        {
            "type": "user/message",
            "seq": 2,
            "time": 1_787_000_000_200,
            "data": {
                "content": [{"type": "text", "text": "inspect app.py"}],
                "source": {"kind": "user"},
                "role": "user",
            },
        },
        {
            "type": "assistant/message",
            "seq": 3,
            "time": 1_787_000_000_300,
            "data": {
                "message": {
                    "role": "assistant",
                    "content": [
                        {"type": "reasoning", "text": "I will inspect the file."},
                        {"type": "text", "text": "The file looks healthy."},
                    ],
                }
            },
        },
        {
            "type": "permission/preset",
            "seq": 4,
            "time": 1_787_000_000_400,
            "data": {"preset": "workspace-write"},
        },
        {
            "type": "session/title",
            "seq": 5,
            "time": 1_787_000_000_500,
            "data": {"title": "Inspect app", "source": {"kind": "fallback"}},
        },
        {
            "type": "turn/end",
            "seq": 6,
            "time": 1_787_000_000_600,
            "data": {"turn": 1, "reason": {"kind": "completed"}},
        },
    ]
    body = "\n".join(json.dumps(event) for event in events) + "\n"
    path = session_dir / ("session.jsonl.zstd" if compressed else "session.jsonl")
    if compressed:
        if shutil.which("zstd") is None:
            pytest.skip("zstd executable is required for compressed artifact coverage")
        result = subprocess.run(
            ["zstd", "--quiet", "--stdout"],
            input=body.encode(),
            stdout=subprocess.PIPE,
            check=True,
        )
        path.write_bytes(result.stdout)
    else:
        path.write_text(body, encoding="utf-8")
    return path


def test_public_module_spec_is_discoverable():
    assert deepseek_install.MODULE["cell_type"] == "deepseek"
    assert deepseek_install.MODULE["source_arg"] == "--dsh-dir"
    assert deepseek_install.MODULE["instructions_from"] == ("deepseek", "claude_code")
    assert deepseek_install.MODULE["skill"] == "flex:sessions:deepseek"


@pytest.mark.parametrize("compressed", [False, True])
def test_transpile_preserves_native_events_and_shared_projection(tmp_path: Path, compressed: bool):
    source = tmp_path / "dsh"
    _write_session(source, compressed=compressed)
    conn = _cell(tmp_path / "deepseek.db")

    stats = transpile(source, conn)

    assert stats["sessions"] == 1
    assert stats["events"] == 6
    assert conn.execute("SELECT COUNT(*) FROM _types_deepseek_event").fetchone()[0] == 6
    sidecar = conn.execute(
        """
        SELECT provider, model, reasoning_effort, session_title, completed
        FROM _types_deepseek_session
        """
    ).fetchone()
    assert tuple(sidecar) == (
        "deepseek-official",
        "deepseek-v4-flash",
        "high",
        "Inspect app",
        1,
    )
    source_row = conn.execute(
        "SELECT source, title, model, message_count FROM _raw_sources"
    ).fetchone()
    assert tuple(source_row) == ("deepseek:session-deepseek-fixture", "Inspect app", "deepseek-v4-flash", 4)
    assert conn.execute(
        "SELECT DISTINCT source_type FROM _edges_source"
    ).fetchone()[0] == "deepseek"
    types = {row[0] for row in conn.execute("SELECT type FROM _types_message")}
    assert {"user_prompt", "agent_thought", "assistant", "agent_config"} <= types
    assert conn.execute(
        "SELECT COUNT(*) FROM chunks_fts WHERE chunks_fts MATCH 'inspect'"
    ).fetchone()[0] >= 1
    conn.close()


def test_transpile_rebuild_is_idempotent(tmp_path: Path):
    source = tmp_path / "dsh"
    _write_session(source)
    conn = _cell(tmp_path / "deepseek.db")

    first = transpile(source, conn)
    second = transpile(source, conn)

    assert first == second
    assert conn.execute("SELECT COUNT(*) FROM _raw_chunks").fetchone()[0] == first["chunks"]
    assert conn.execute("SELECT COUNT(*) FROM _types_deepseek_event").fetchone()[0] == first["events"]
    conn.close()


def test_tool_call_and_result_events_enter_shared_operation_surface(tmp_path: Path):
    source = tmp_path / "dsh" / "--workspace--" / "session-tools"
    source.mkdir(parents=True)
    events = [
        {
            "type": "session", "version": 0, "id": "session-tools",
            "createdAt": 1_787_000_000_000, "cwd": "/repo", "delegationDepth": 0,
        },
        {
            "type": "tool/call", "seq": 1, "time": 1_787_000_000_100,
            "data": {
                "callId": "call-1", "name": "Write",
                "arguments": json.dumps({"path": "/repo/app.py", "content": "print('ok')\n"}),
            },
        },
        {
            "type": "tool/result", "seq": 2, "time": 1_787_000_000_200,
            "data": {
                "callId": "call-1", "isError": False,
                "message": {"content": [{"type": "text", "text": "written"}]},
            },
        },
    ]
    (source / "session.jsonl").write_text(
        "\n".join(json.dumps(event) for event in events) + "\n", encoding="utf-8"
    )
    conn = _cell(tmp_path / "deepseek.db")

    stats = transpile(tmp_path / "dsh", conn)

    assert stats["chunks"] == 2
    ops = [tuple(row) for row in conn.execute(
        "SELECT tool_name, target_file, success FROM _edges_tool_ops ORDER BY rowid"
    )]
    assert ("Write", "/repo/app.py", None) in ops
    assert any(name == "tool:call-1" and success == 1 for name, _path, success in ops)
    conn.close()
