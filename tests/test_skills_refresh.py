import sqlite3

import pytest


pytestmark = pytest.mark.unit


def _skills_db():
    db = sqlite3.connect(":memory:")
    db.execute("""
        CREATE TABLE _types_skills (
            chunk_id TEXT PRIMARY KEY,
            chunk_type TEXT,
            github_owner TEXT,
            github_repo TEXT,
            stars INTEGER
        )
    """)
    db.execute("""
        CREATE TABLE _edges_source (
            chunk_id TEXT NOT NULL,
            source_id TEXT NOT NULL
        )
    """)
    return db


def _catalog(db, source_id, stars=None):
    owner, repo = source_id.split("/", 1)
    chunk_id = f"{source_id}:0"
    db.execute(
        "INSERT INTO _types_skills VALUES (?, 'catalog', ?, ?, ?)",
        (chunk_id, owner, repo, stars),
    )
    db.execute(
        "INSERT INTO _edges_source VALUES (?, ?)",
        (chunk_id, source_id),
    )


def test_expand_skills_skips_sources_with_negative_artifact_probe(capsys):
    from flex.modules.skills.compile import expand

    db = _skills_db()
    _catalog(db, "owner/checked")
    _catalog(db, "owner/pending")
    expand._ensure_probe_status(db)
    expand._mark_probe(db, "owner/checked", "artifacts", "not_found")

    expand.expand_skills(db, dry_run=True)

    assert "Would check up to 1 repos" in capsys.readouterr().out


def test_expand_enrich_skips_sources_with_negative_metadata_probe(capsys):
    from flex.modules.skills.compile import expand

    db = _skills_db()
    _catalog(db, "owner/missing")
    _catalog(db, "owner/pending")
    expand._ensure_probe_status(db)
    expand._mark_probe(db, "owner/missing", "metadata", "not_found")

    expand.expand_enrich(db, dry_run=True)

    assert "Would enrich up to 1 repos" in capsys.readouterr().out
