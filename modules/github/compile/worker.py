"""
GitHub Issues database compiler -- ingests GitHub issues into a Flex database.

Source = issue (one GitHub issue + its comments).
Chunk = issue body (position 0) OR individual comment (position 1..N).

Entry point:
    flex init --module github
"""

import argparse
import contextlib
import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from datetime import datetime, timezone

from flex.core import open_cell, get_meta, set_meta, validate_cell, log_op
from flex.compile.edges_schema import edges_source_ddl


# =====================================================
# SCHEMA DDL
# =====================================================

SCHEMA_DDL = f"""
{edges_source_ddl('github')}
-- RAW LAYER
CREATE TABLE IF NOT EXISTS _raw_chunks (
    id TEXT PRIMARY KEY,
    content TEXT,
    embedding BLOB,
    timestamp INTEGER
);

CREATE TABLE IF NOT EXISTS _raw_sources (
    source_id TEXT PRIMARY KEY,
    title TEXT,
    source TEXT,
    file_date TEXT,
    author TEXT,
    score INTEGER DEFAULT 0,
    num_comments INTEGER DEFAULT 0,
    url TEXT,
    repo TEXT,
    issue_number INTEGER,
    state TEXT,
    labels TEXT,
    embedding BLOB
);

-- TYPES LAYER (github-specific metadata per chunk)
CREATE TABLE IF NOT EXISTS _types_github (
    chunk_id TEXT PRIMARY KEY,
    item_type TEXT,
    author TEXT,
    score INTEGER DEFAULT 0,
    url TEXT,
    repo TEXT,
    issue_number INTEGER,
    state TEXT,
    labels TEXT
);

-- ENRICHMENT LAYER
CREATE TABLE IF NOT EXISTS _enrich_source_graph (
    source_id TEXT PRIMARY KEY,
    centrality REAL,
    is_hub INTEGER DEFAULT 0,
    is_bridge INTEGER DEFAULT 0,
    community_id INTEGER
);

-- PRESETS
CREATE TABLE IF NOT EXISTS _presets (
    name TEXT PRIMARY KEY,
    description TEXT,
    params TEXT DEFAULT '',
    sql TEXT
);

-- METADATA + FTS
CREATE TABLE IF NOT EXISTS _meta (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    content,
    content='_raw_chunks',
    content_rowid='rowid'
);

CREATE TRIGGER IF NOT EXISTS raw_chunks_ai AFTER INSERT ON _raw_chunks BEGIN
    INSERT INTO chunks_fts(rowid, content) VALUES (new.rowid, new.content);
END;
CREATE TRIGGER IF NOT EXISTS raw_chunks_ad AFTER DELETE ON _raw_chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, content) VALUES('delete', old.rowid, old.content);
END;
CREATE TRIGGER IF NOT EXISTS raw_chunks_au AFTER UPDATE ON _raw_chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, content) VALUES('delete', old.rowid, old.content);
    INSERT INTO chunks_fts(rowid, content) VALUES (new.rowid, new.content);
END;
"""


# =====================================================
# Grouping
# =====================================================

def group_into_threads(issues):
    """Group issues into threads (source + children).

    Each issue already has _comments pre-loaded by the API client.
    Returns list of (issue_dict, [comment_dicts]) sorted by created_utc.
    """
    threads = []
    for issue in issues:
        comments = issue.pop("_comments", [])
        # Sort comments by created_utc
        comments.sort(key=lambda c: c.get("created_utc", 0))
        threads.append((issue, comments))

    threads.sort(key=lambda t: t[0].get("created_utc", 0))
    return threads


# =====================================================
# Ingest
# =====================================================

def ingest(threads, db):
    """INSERT threads into chunk-atom tables.

    Each issue -> 1 source + 1 chunk (the issue body).
    Each comment -> 1 chunk linked to the issue's source.
    """
    total_sources = 0
    total_chunks = 0

    for issue, comments in threads:
        source_id = issue.get("source_id", "")
        title = issue.get("title", "")
        author = issue.get("author", "")
        score = issue.get("score", 0)
        num_comments = issue.get("num_comments", 0)
        url = issue.get("url", "")
        created_utc = issue.get("created_utc", 0)
        repo = issue.get("repo", "")
        issue_number = issue.get("issue_number", 0)
        state = issue.get("state", "open")
        labels = issue.get("labels", "[]")

        file_date = ""
        if created_utc:
            dt = datetime.fromtimestamp(created_utc, tz=timezone.utc)
            file_date = dt.strftime("%y%m%d")

        # INSERT source
        db.execute("""
            INSERT OR IGNORE INTO _raw_sources
            (source_id, title, source, file_date, author,
             score, num_comments, url, repo, issue_number,
             state, labels, embedding)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
        """, (source_id, title, url, file_date, author,
              score, num_comments, url, repo, issue_number,
              state, labels))

        # INSERT issue body as chunk 0
        content = issue.get("content", "") or issue.get("body", "") or title
        chunk_id = f"{source_id}:0"

        db.execute("""
            INSERT OR IGNORE INTO _raw_chunks (id, content, embedding, timestamp)
            VALUES (?, ?, NULL, ?)
        """, (chunk_id, content, created_utc))

        db.execute("""
            INSERT OR IGNORE INTO _edges_source
            (chunk_id, source_id, source_type, position)
            VALUES (?, ?, 'github', 0)
        """, (chunk_id, source_id))

        db.execute("""
            INSERT OR IGNORE INTO _types_github
            (chunk_id, item_type, author, score, url, repo, issue_number, state, labels)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (chunk_id, "issue", author, score, url, repo, issue_number, state, labels))

        total_chunks += 1

        # INSERT comments as chunks 1..N
        for i, comment in enumerate(comments, 1):
            c_chunk_id = f"{source_id}:{i}"
            c_content = comment.get("content", "") or comment.get("body", "") or ""
            c_author = comment.get("author", "")
            c_score = comment.get("score", 0)
            c_created = comment.get("created_utc", 0)
            c_url = comment.get("url", "")

            if not c_content or c_content in ("[deleted]", "[removed]"):
                continue

            db.execute("""
                INSERT OR IGNORE INTO _raw_chunks (id, content, embedding, timestamp)
                VALUES (?, ?, NULL, ?)
            """, (c_chunk_id, c_content, c_created))

            db.execute("""
                INSERT OR IGNORE INTO _edges_source
                (chunk_id, source_id, source_type, position)
                VALUES (?, ?, 'github', ?)
            """, (c_chunk_id, source_id, i))

            db.execute("""
                INSERT OR IGNORE INTO _types_github
                (chunk_id, item_type, author, score, url, repo, issue_number, state, labels)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (c_chunk_id, "comment", c_author, c_score, c_url,
                  repo, issue_number, state, labels))

            total_chunks += 1

        db.commit()
        total_sources += 1

    return total_sources, total_chunks


def embed_new(db, *args, **kwargs):
    """Vectors for the rows that have none. Without the model the rows are kept, found by words, and embedded later."""
    from flex.compile.embed import embed_new as embed

    try:
        return embed(db, *args, **kwargs)
    except RuntimeError as error:
        if "requires missing model" not in str(error):
            raise
        print("  No embedding model: search by words works, search by meaning does not. Run flex init to get it.")
        return 0


# =====================================================
# CLI
# =====================================================

def database_for(cell: str, append: bool = False, instead: str = "Use --append to add to it, or another name"):
    """(name, path, new) of the database to write. It stops rather than replace one or leave flex's folder."""
    from flex.registry import CELLS_DIR, get_cell_metadata

    name = Path(cell).stem if cell.endswith('.db') else cell
    held = get_cell_metadata(name)
    if cell.endswith('.db'):
        path = Path(cell).expanduser()
    else:
        path = Path(held['path']) if held else CELLS_DIR / f"{name}.db"
    if path.resolve().parent != CELLS_DIR.resolve():
        sys.exit(f"{path} is outside flex's databases folder ({CELLS_DIR}). Nothing was changed.")
    if held and Path(held['path']).resolve() != path.resolve():
        sys.exit(f"{name!r} is registered for another file. Nothing was changed.")
    new = not path.exists()
    if held or not new:
        if not append:
            sys.exit(f"Database {name!r} already exists; nothing was changed. {instead}.")
        kind = held['cell_type'] if held else None
        if not kind:
            with contextlib.closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
                row = db.execute("SELECT value FROM _meta WHERE key = 'cell_type'").fetchone()
            kind = row[0] if row else None
        if kind != 'github':
            sys.exit(f"Database {name!r} does not hold github data; nothing was changed.")
    CELLS_DIR.mkdir(parents=True, exist_ok=True)
    return name, str(path), new


@contextlib.contextmanager
def half_made(path: str, new: bool):
    """A database that was not finished is removed by the run that made it, and by no other."""
    try:
        yield
    except BaseException:
        if new:
            for suffix in ('', '-wal', '-shm'):
                with contextlib.suppress(OSError):
                    Path(f"{path}{suffix}").unlink(missing_ok=True)
        raise


def main():
    parser = argparse.ArgumentParser(
        description='Index GitHub Issues data into a Flex database')
    parser.add_argument('--cell', default='github',
                        help='Database name or path (default: github)')
    parser.add_argument('--repos', default=None,
                        help='Comma-separated repos (owner/name)')
    parser.add_argument('--queries', default=None,
                        help='Comma-separated search queries')
    parser.add_argument('--since', default='30d',
                        help='How far back to pull (default: 30d)')
    parser.add_argument('--graph', action='store_true',
                        help='Build similarity graph after ingest')
    parser.add_argument('--append', action='store_true',
                        help='Append to existing database')
    parser.add_argument('--dry-run', action='store_true',
                        help='Show stats without indexing')
    parser.add_argument('--description', default=None,
                        help='Database description')
    parser.add_argument('--max-issues', type=int, default=None,
                        help='Max issues to pull per run (default: 50)')
    parser.add_argument('--max-comments', type=int, default=None,
                        help='Max comments per issue (default: 25)')
    parser.add_argument('--refresh-interval', type=int, default=86400,
                        help='Registry refresh interval in seconds (default: 86400)')
    parser.add_argument('--no-schedule', action='store_true',
                        help='Register as static instead of scheduled refresh')
    args = parser.parse_args()

    from flex.modules.github.compile.github_api import (
        pull_issues, DEFAULT_MAX_ISSUES, DEFAULT_MAX_COMMENTS_PER_ISSUE,
    )

    max_issues = DEFAULT_MAX_ISSUES if args.max_issues is None else args.max_issues
    max_comments = (
        DEFAULT_MAX_COMMENTS_PER_ISSUE
        if args.max_comments is None
        else args.max_comments
    )

    # Parse --since
    since_days = int(args.since.strip().lower().rstrip('d'))
    after_ts = int(time.time()) - (since_days * 86400)

    repos = [v.strip() for v in (args.repos or '').split(',') if v.strip()]
    queries = [v.strip() for v in (args.queries or '').split(',') if v.strip()]
    if not repos and not queries:
        sys.exit("Name repositories or searches, for example: --repos owner/repo")
    if not args.dry_run:
        cell_name, cell_path, new = database_for(args.cell, args.append)

    # Pull data
    print(f"Pulling GitHub issues (since {since_days}d ago)...")
    print(f"  Repos: {repos}")
    print(f"  Queries: {queries}")
    print(f"  Limits: max_issues={max_issues}, max_comments={max_comments}")
    from flex.modules.github.compile import github_api
    all_issues = pull_issues(
        queries=queries,
        repos=repos,
        after_ts=after_ts,
        max_issues=max_issues,
        max_comments_per_issue=max_comments,
    )

    # Group into threads
    threads = group_into_threads(all_issues)
    print(f"  {len(threads)} issues with comments")

    if args.dry_run:
        total_chunks = sum(1 + len(cs) for _, cs in threads)
        print(f"  Would create: {len(threads)} sources, ~{total_chunks} chunks")
        return

    with half_made(cell_path, new):
        db = open_cell(cell_path)
        if new:
            db.executescript(SCHEMA_DDL)

        t0 = time.time()

        # Ingest
        sources, chunks = ingest(threads, db)
        print(f"  Ingested: {sources} sources, {chunks} chunks")

        validate_cell(db)

        # Embed
        print("  Embedding...")
        embedded = embed_new(db)
        print(f"  Embedded: {embedded} chunks")

        # Log
        log_op(db, 'github_ingest', '_raw_chunks',
               params={'sources': sources, 'chunks': chunks, 'embedded': embedded},
               rows_affected=chunks,
               source='github/compile/worker.py')
        db.commit()

        # Graph (runs as subprocess to avoid engine import coupling)
        if args.graph:
            import subprocess
            print("  Building similarity graph...")
            subprocess.run([sys.executable, '-m', 'flex.manage.meditate',
                            '--cell', cell_path], check=True)

        # Views
        views_dir = Path(__file__).parent.parent / 'stock' / 'views'
        if views_dir.exists():
            from flex.views import install_views
            install_views(db, views_dir)
        from flex.views import regenerate_views
        regenerate_views(db, {'chunks': 'chunk', 'sources': 'source'})

        # Metadata
        set_meta(db, 'cell_type', 'github')
        from flex.manage.install_presets import ensure_cell_presets
        ensure_cell_presets(db, 'github')
        if new:
            set_meta(db, 'description', args.description or 'GitHub Issues content')
            set_meta(db, 'created_at', datetime.now(timezone.utc).isoformat())
        max_ts = db.execute("SELECT MAX(timestamp) FROM _raw_chunks").fetchone()[0] or 0
        # A pull the rate limit cut short leaves the cursor before what was not reached.
        if not github_api.rate_limited:
            set_meta(db, 'last_pull_ts', str(max_ts))
        elif new:
            set_meta(db, 'last_pull_ts', str(after_ts))
        set_meta(db, 'last_pull_at', datetime.now(timezone.utc).isoformat())
        repos = list(dict.fromkeys(json.loads(get_meta(db, 'repos') or '[]') + repos))
        queries = list(dict.fromkeys(json.loads(get_meta(db, 'queries') or '[]') + queries))
        set_meta(db, 'repos', json.dumps(repos))
        set_meta(db, 'queries', json.dumps(queries))
        set_meta(db, 'max_issues', str(max_issues))
        set_meta(db, 'max_comments_per_issue', str(max_comments))

        # Register
        from flex.registry import get_cell_metadata, register_cell
        lifecycle = 'static' if args.no_schedule else 'refresh'
        if not get_cell_metadata(cell_name):
            register_cell(
                name=cell_name, path=cell_path, cell_type='github',
                description=args.description or 'GitHub Issues content',
                lifecycle=lifecycle,
                refresh_interval=None if args.no_schedule else args.refresh_interval,
                refresh_module=None if args.no_schedule else 'flex.modules.github.compile.refresh',
                publish=True,
            )

        elapsed = time.time() - t0
        print(f"\nDone in {elapsed:.1f}s -- {cell_path}")
        db.close()


if __name__ == '__main__':
    main()
