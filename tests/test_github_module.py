import argparse
import json
import sqlite3

import pytest

from through_flexsql import run_preset


pytestmark = pytest.mark.unit


def _issue(number: int, comments: int = 0) -> dict:
    return {
        "number": number,
        "created_at": "2026-05-27T12:00:00Z",
        "title": f"Issue {number}",
        "body": f"Body {number}",
        "user": {"login": "octo"},
        "reactions": {"total_count": number},
        "labels": [{"name": "bug"}],
        "state": "open",
        "html_url": f"https://github.com/example/repo/issues/{number}",
        "comments": comments,
        "repository_url": "https://api.github.com/repos/example/repo",
    }


def _comment(comment_id: int) -> dict:
    return {
        "id": comment_id,
        "created_at": "2026-05-27T12:30:00Z",
        "body": f"Comment {comment_id}",
        "user": {"login": "helper"},
        "reactions": {"total_count": 0},
        "html_url": f"https://github.com/example/repo/issues/1#issuecomment-{comment_id}",
    }


def test_github_api_pull_respects_issue_and_comment_limits(monkeypatch):
    from flex.modules.github.compile import github_api

    def fake_fetch(url):
        if "/comments" in url:
            return [_comment(1), _comment(2)], {}
        return [_issue(1, comments=2), _issue(2, comments=2), _issue(3, comments=2)], {}

    monkeypatch.setattr(github_api, "api_fetch", fake_fetch)
    monkeypatch.setattr(github_api.time, "sleep", lambda _seconds: None)

    issues = github_api.pull_issues(
        repos=["example/repo"],
        queries=[],
        max_issues=2,
        max_comments_per_issue=1,
        quiet=True,
    )

    assert [issue["issue_number"] for issue in issues] == [1, 2]
    assert [len(issue["_comments"]) for issue in issues] == [1, 1]


def test_github_module_spec_discovers_stock_assets():
    from flex.modules import specs

    specs.discover_module_specs.cache_clear()

    spec = specs.module_spec_for("github")

    assert spec is not None
    assert spec["release_posture"] == "public"
    assert specs.stock_subdirs("github", "views_from", "views")
    assert specs.stock_subdirs("github", "presets_from", "presets")


def test_github_install_registers_query_surface_and_orient(monkeypatch, tmp_path):
    from rich.console import Console

    from flex.modules import specs
    from flex.modules.github import install as github_install
    from flex.modules.github.compile import github_api, worker
    from flex.retrieve.presets import PresetLoader
    import flex.registry as registry

    flex_home = tmp_path / ".flex"
    monkeypatch.setattr(registry, "FLEX_HOME", flex_home)
    monkeypatch.setattr(registry, "CELLS_DIR", flex_home / "cells")
    monkeypatch.setattr(registry, "REGISTRY_DB", flex_home / "registry.db")
    specs.discover_module_specs.cache_clear()

    def fake_pull(**kwargs):
        assert kwargs["repos"] == ["example/repo"]
        assert kwargs["queries"] == []
        assert kwargs["max_issues"] == 1
        assert kwargs["max_comments_per_issue"] == 1
        issue = github_api.normalize_issue(_issue(1, comments=1), "example", "repo")
        issue["_comments"] = [github_api.normalize_comment(_comment(11), "example", "repo", 1)]
        return [issue]

    monkeypatch.setattr(github_api, "_get_token", lambda: None)
    monkeypatch.setattr(github_api, "pull_issues", fake_pull)
    monkeypatch.setattr(worker, "embed_new", lambda _db: 2)

    args = argparse.Namespace(
        github_cell="github-test",
        github_repos="example/repo",
        github_queries="",
        github_since="1d",
        github_max_issues=1,
        github_max_comments=1,
        github_refresh_interval=86400,
        github_graph=False,
        github_static=False,
        _model_ok=True,
    )

    github_install.run(args, Console(record=True))

    row = registry.get_cell_metadata("github-test")
    assert row is not None
    assert row["cell_type"] == "github"
    assert row["lifecycle"] == "refresh"
    assert row["refresh_module"] == "flex.modules.github.compile.refresh"

    db = sqlite3.connect(row["path"])
    db.row_factory = sqlite3.Row
    try:
        views = {
            r[0] for r in db.execute(
                "SELECT name FROM sqlite_master WHERE type='view'"
            )
        }
        presets = set(PresetLoader(db, cell_name="github-test").list_presets())
        preset_count = db.execute("SELECT COUNT(*) FROM _presets").fetchone()[0]
        meta = dict(db.execute("SELECT key, value FROM _meta"))
        orient = run_preset(db, "orient")
    finally:
        db.close()

    assert {"chunks", "sources", "issues", "posts"}.issubset(views)
    assert {"orient", "open-issues", "reply-targets"}.issubset(presets)
    assert preset_count > 0
    assert meta["repos"] == json.dumps(["example/repo"])
    assert meta["queries"] == json.dumps([])
    assert meta["max_issues"] == "1"
    assert meta["max_comments_per_issue"] == "1"
    # Instructions live in skills; orient no longer mounts _flex_docs.
    assert not any(block["query"] == "cell_docs" for block in orient)
    assert not any(block.get("error") for block in orient)


def test_github_refresh_uses_stored_limits(monkeypatch, tmp_path):
    from flex.core import open_cell, set_meta
    from flex.modules.github.compile import github_api
    from flex.modules.github.compile import refresh as github_refresh
    from flex.modules.github.compile.worker import SCHEMA_DDL

    cell = tmp_path / "github-refresh.db"
    db = open_cell(str(cell))
    db.executescript(SCHEMA_DDL)
    set_meta(db, "repos", json.dumps(["example/repo"]))
    set_meta(db, "queries", json.dumps([]))
    set_meta(db, "max_issues", "3")
    set_meta(db, "max_comments_per_issue", "2")
    db.close()

    seen = {}

    def fake_pull(**kwargs):
        seen.update(kwargs)
        issue = github_api.normalize_issue(_issue(2, comments=0), "example", "repo")
        issue["_comments"] = []
        return [issue]

    monkeypatch.setattr(github_refresh, "pull_issues", fake_pull)
    monkeypatch.setattr(github_refresh, "embed_new", lambda _db: 1)

    result = github_refresh.refresh(str(cell), graph=False)

    assert result["sources"] == 1
    assert seen["max_issues"] == 3
    assert seen["max_comments_per_issue"] == 2
