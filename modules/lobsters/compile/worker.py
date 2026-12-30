"""
Lobsters database compiler — ingests Lobsters data into a Flex database.

Source = story (one top-level story + its comments).
Chunk = individual story or comment.

Entry point:
    flex init --module lobsters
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
from flex.manage.chunk_type import upsert_chunk_type


# =================================================
# SCHEMA DDL
# =================================================

SCHEMA_DDL = f"""
{edges_source_ddl('lobsters')}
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
    tags TEXT,
    story_url TEXT,
    embedding BLOB
);

-- TYPES LAYER (lobsters-specific metadata per chunk)
CREATE TABLE IF NOT EXISTS _types_lobsters (
    chunk_id TEXT PRIMARY KEY,
    item_type TEXT,
    author TEXT,
    score INTEGER DEFAULT 0,
    url TEXT,
    tags TEXT,
    depth INTEGER DEFAULT 0,
    parent_id TEXT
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


_SOURCE_COLUMNS = {
    "source": "TEXT",
    "file_date": "TEXT",
    "author": "TEXT",
    "score": "INTEGER DEFAULT 0",
    "num_comments": "INTEGER DEFAULT 0",
    "url": "TEXT",
    "tags": "TEXT",
    "story_url": "TEXT",
}


_EDGE_COLUMNS = {
    "source_type": "TEXT DEFAULT 'lobsters'",
    "position": "INTEGER",
}


def ensure_lobsters_schema(db) -> list[str]:
    """Upgrade an SDK-shaped Lobsters database to the module source contract."""
    tables = {
        row[0] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name IN ('_raw_sources', '_edges_source')"
        )
    }
    source_columns = (
        {row[1] for row in db.execute("PRAGMA table_info(_raw_sources)")}
        if '_raw_sources' in tables else set()
    )
    edge_columns = (
        {row[1] for row in db.execute("PRAGMA table_info(_edges_source)")}
        if '_edges_source' in tables else set()
    )
    added = []
    source_alters = []
    for name, declaration in _SOURCE_COLUMNS.items():
        if source_columns and name not in source_columns:
            source_alters.append(
                f"ALTER TABLE _raw_sources ADD COLUMN [{name}] {declaration};"
            )
            added.append(name)
    edge_alters = []
    for name, declaration in _EDGE_COLUMNS.items():
        if edge_columns and name not in edge_columns:
            edge_alters.append(
                f"ALTER TABLE _edges_source ADD COLUMN [{name}] {declaration};"
            )

    # A legacy two-column table can carry repeated source links. Remove only
    # exact duplicate relationships before SCHEMA_DDL installs its unique
    # (chunk_id, source_id) index; distinct chunk/source relationships remain.
    dedupe_edges = ""
    if {'chunk_id', 'source_id'} <= edge_columns:
        dedupe_edges = """
        DELETE FROM _edges_source
        WHERE rowid NOT IN (
            SELECT MIN(rowid)
            FROM _edges_source
            GROUP BY chunk_id, source_id
        );
        """

    # Keep the data cleanup, schema creation, and column migrations together
    # so a failure rolls back the migration rather than leaving a half-shaped
    # Lobsters database.
    # Reconstructing the omitted source fields is also kept in that migration
    # transaction, so a future refresh never sees a partially upgraded row.
    try:
        db.executescript(f"""
        BEGIN;
        {dedupe_edges}
        {SCHEMA_DDL}
        {' '.join(source_alters)}
        {' '.join(edge_alters)}
        UPDATE _edges_source
        SET source_type = 'lobsters'
        WHERE source_type IS NULL OR TRIM(source_type) = '';

        UPDATE _raw_sources AS src SET
          author = COALESCE(author, (SELECT t.author FROM _edges_source e
            JOIN _types_lobsters t ON t.chunk_id=e.chunk_id
            WHERE e.source_id=src.source_id AND t.item_type='story' LIMIT 1)),
          score = COALESCE((SELECT t.score FROM _edges_source e
            JOIN _types_lobsters t ON t.chunk_id=e.chunk_id
            WHERE e.source_id=src.source_id AND t.item_type='story' LIMIT 1), score),
          url = COALESCE(url, (SELECT t.url FROM _edges_source e
            JOIN _types_lobsters t ON t.chunk_id=e.chunk_id
            WHERE e.source_id=src.source_id AND t.item_type='story' LIMIT 1)),
          tags = COALESCE(tags, (SELECT t.tags FROM _edges_source e
            JOIN _types_lobsters t ON t.chunk_id=e.chunk_id
            WHERE e.source_id=src.source_id AND t.item_type='story' LIMIT 1)),
          num_comments = (SELECT COUNT(*) FROM _edges_source e
            JOIN _types_lobsters t ON t.chunk_id=e.chunk_id
            WHERE e.source_id=src.source_id AND t.item_type='comment'),
          file_date = COALESCE(file_date, (SELECT SUBSTR(STRFTIME('%Y%m%d', c.timestamp, 'unixepoch'),3)
            FROM _edges_source e JOIN _raw_chunks c ON c.id=e.chunk_id
            JOIN _types_lobsters t ON t.chunk_id=e.chunk_id
            WHERE e.source_id=src.source_id AND t.item_type='story' LIMIT 1))
        ;
        UPDATE _raw_sources
        SET source=COALESCE(source,url), story_url=COALESCE(story_url,url);
        COMMIT;
        """)
    except Exception:
        db.rollback()
        raise
    return added


# =================================================
# Grouping
# =================================================

def group_into_threads(stories):
    """Stories already come with comments attached from the API client.

    Returns list of (story_dict, [comment_dicts]) sorted by created_utc.
    """
    threads = []
    for story in stories:
        comments = story.get("comments", [])
        threads.append((story, comments))

    threads.sort(key=lambda t: t[0].get("created_utc", 0))
    return threads


# =================================================
# Ingest
# =================================================

def ingest(threads, db):
    """INSERT threads into chunk-atom tables.

    Each story -> 1 source + 1 chunk.
    Each comment -> 1 chunk linked to the story's source.
    """
    total_sources = 0
    total_chunks = 0

    for story, comments in threads:
        short_id = story.get("id", "")
        source_id = f"lob_{short_id}"
        title = story.get("title", "")
        author = story.get("author", "")
        score = story.get("score", 0)
        num_comments = story.get("num_comments", 0)
        url = story.get("url", "")
        story_url = story.get("story_url", "")
        created_utc = story.get("created_utc", 0)
        tags = json.dumps(story.get("tags", []))
        file_date = ""
        if created_utc:
            dt = datetime.fromtimestamp(created_utc, tz=timezone.utc)
            file_date = dt.strftime("%y%m%d")

        # INSERT source
        db.execute("""
            INSERT OR IGNORE INTO _raw_sources
            (source_id, title, source, file_date, author,
             score, num_comments, url, tags, story_url, embedding)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
        """, (source_id, title, url, file_date, author,
              score, num_comments, url, tags, story_url))

        # INSERT story as chunk 0
        content = story.get("content", "") or title
        chunk_id = f"{source_id}:0"

        db.execute("""
            INSERT OR IGNORE INTO _raw_chunks (id, content, embedding, timestamp)
            VALUES (?, ?, NULL, ?)
        """, (chunk_id, content, created_utc))

        db.execute("""
            INSERT OR IGNORE INTO _edges_source
            (chunk_id, source_id, source_type, position)
            VALUES (?, ?, 'lobsters', 0)
        """, (chunk_id, source_id))

        db.execute("""
            INSERT OR IGNORE INTO _types_lobsters
            (chunk_id, item_type, author, score, url, tags, depth, parent_id)
            VALUES (?, 'story', ?, ?, ?, ?, 0, NULL)
        """, (chunk_id, author, score, url, tags))
        upsert_chunk_type(db, chunk_id, 'story')

        total_chunks += 1

        # INSERT comments as chunks 1..N
        for i, comment in enumerate(comments, 1):
            c_chunk_id = f"{source_id}:{i}"
            c_body = comment.get("content", "") or comment.get("body", "") or ""
            c_author = comment.get("author", "")
            c_score = comment.get("score", 0)
            c_created = comment.get("created_utc", 0)
            c_depth = comment.get("depth", 0)
            c_parent = comment.get("parent_id", "")
            c_url = comment.get("url", "")

            if not c_body or c_body in ("[deleted]", "[removed]"):
                continue

            db.execute("""
                INSERT OR IGNORE INTO _raw_chunks (id, content, embedding, timestamp)
                VALUES (?, ?, NULL, ?)
            """, (c_chunk_id, c_body, c_created))

            db.execute("""
                INSERT OR IGNORE INTO _edges_source
                (chunk_id, source_id, source_type, position)
                VALUES (?, ?, 'lobsters', ?)
            """, (c_chunk_id, source_id, i))

            db.execute("""
                INSERT OR IGNORE INTO _types_lobsters
                (chunk_id, item_type, author, score, url, tags, depth, parent_id)
                VALUES (?, 'comment', ?, ?, ?, NULL, ?, ?)
            """, (c_chunk_id, c_author, c_score, c_url, c_depth, c_parent))
            upsert_chunk_type(db, c_chunk_id, 'comment')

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


# =================================================
# CLI
# =================================================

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
        if kind != 'lobsters':
            sys.exit(f"Database {name!r} does not hold lobsters data; nothing was changed.")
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
        description='Index Lobsters data into a Flex database')
    parser.add_argument('--cell', default='lobsters',
                        help='Database name or path (default: lobsters)')
    parser.add_argument('--tags', default=None,
                        help='Comma-separated tags to pull (required)')
    parser.add_argument('--pages', default=3, type=int,
                        help='Number of newest pages to pull (default: 3)')
    parser.add_argument('--since', default='30d',
                        help='How far back to pull (default: 30d)')
    parser.add_argument('--limit', default=None, type=int,
                        help='Maximum number of unique stories to ingest')
    parser.add_argument('--graph', action='store_true',
                        help='Build similarity graph after ingest')
    parser.add_argument('--append', action='store_true',
                        help='Append to existing database')
    parser.add_argument('--dry-run', action='store_true',
                        help='Show stats without indexing')
    parser.add_argument('--description', default=None,
                        help='Database description')
    args = parser.parse_args()

    from flex.modules.lobsters.compile.lobsters_api import (
        pull_stories_with_comments,
    )

    # Parse --since
    since_days = int(args.since.strip().lower().rstrip('d'))
    after_ts = int(time.time()) - (since_days * 86400)

    # Parse --tags
    tags = [t.strip() for t in (args.tags or '').split(',') if t.strip()]
    if not tags:
        sys.exit("Name tags, for example: --tags rust,databases")
    if not args.dry_run:
        cell_name, cell_path, new = database_for(args.cell, args.append)

    print(f"Pulling Lobsters stories...")
    print(f"  Tags: {', '.join(tags)}")
    print(f"  Since: {datetime.fromtimestamp(after_ts, tz=timezone.utc).date()}")
    print()

    stories = pull_stories_with_comments(
        tags=tags, pages=args.pages, after=after_ts, limit=args.limit)
    threads = group_into_threads(stories)

    if args.dry_run:
        total_chunks = sum(1 + len(cs) for _, cs in threads)
        print(f"  Would create: {len(threads)} sources, ~{total_chunks} chunks")
        return

    with half_made(cell_path, new):
        db = open_cell(cell_path)

        # Create schema
        if new:
            db.executescript(SCHEMA_DDL)
            print("  Schema created.")
        ensure_lobsters_schema(db)

        # Table/index/trigger for _enrich_chunk_type — unconditional (not
        # gated on args.append) so an append-mode ingest against a database built
        # before this fix also gets the guard.
        from flex.manage.chunk_type import ensure_chunk_type_schema
        ensure_chunk_type_schema(db)

        t0 = time.time()

        # Ingest
        sources, chunks = ingest(threads, db)
        print(f"  Ingested: {sources} sources, {chunks} chunks")

        # Validate
        validate_cell(db)
        print("  Validation passed.")

        # Embed
        print("  Embedding...")
        embedded = embed_new(db)
        print(f"  Embedded: {embedded} chunks")

        # Log op
        log_op(db, 'lobsters_ingest', '_raw_chunks',
               params={'tags': tags, 'sources': sources,
                       'chunks': chunks, 'embedded': embedded},
               rows_affected=chunks,
               source='lobsters/compile/worker.py')
        db.commit()

        # Graph (optional — runs as subprocess to avoid engine import coupling)
        if args.graph:
            import subprocess
            print("  Building similarity graph...")
            subprocess.run([sys.executable, '-m', 'flex.manage.meditate',
                            '--cell', cell_path], check=True)

        # Install views
        views_dir = Path(__file__).parent.parent / 'stock' / 'views'
        if views_dir.exists():
            from flex.views import install_views
            install_views(db, views_dir)
            print("  Curated views installed.")

        # Regenerate auto views
        from flex.views import regenerate_views
        regenerate_views(db)
        print("  Views regenerated.")

        # Set metadata
        set_meta(db, 'cell_type', 'lobsters')
        if new:
            set_meta(db, 'description', args.description or 'Lobsters stories and comments')
            set_meta(db, 'created_at', datetime.now(timezone.utc).isoformat())
        max_ts = db.execute("SELECT MAX(timestamp) FROM _raw_chunks").fetchone()[0] or 0
        set_meta(db, 'last_pull_ts', str(max_ts))
        set_meta(db, 'last_pull_at', datetime.now(timezone.utc).isoformat())
        tags = list(dict.fromkeys(json.loads(get_meta(db, 'tags') or '[]') + tags))
        set_meta(db, 'tags', json.dumps(tags))
        set_meta(db, 'pages', str(args.pages))

        # Register
        from flex.registry import get_cell_metadata, register_cell
        if not get_cell_metadata(cell_name):
            register_cell(
                name=cell_name,
                path=cell_path,
                cell_type='lobsters',
                description=args.description or 'Lobsters stories and comments',
                lifecycle='refresh',
                refresh_interval=6 * 60 * 60,
                refresh_module='flex.modules.lobsters.compile.refresh',
                active=True,
                unlisted=False,
            )
            print(f"  Registered as '{cell_name}'")

        elapsed = time.time() - t0
        print(f"\nDone in {elapsed:.1f}s — {cell_path}")
        db.close()


if __name__ == '__main__':
    main()
