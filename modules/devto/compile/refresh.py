"""
Incremental Dev.to database refresh.

Reads last_pull_ts from database _meta, pulls new articles since then,
ingests, embeds, and optionally rebuilds the graph.

Idempotent: INSERT OR IGNORE means re-running is safe.

Usage:
    python -m flex.refresh --databases devto
    python -m flex.refresh --databases devto --dry-run
"""

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from flex.core import open_cell, get_meta, set_meta, log_op
from flex.modules.devto.compile.forem_api import (
    pull_articles, pull_articles_by_author, pull_comments,
)
from flex.modules.devto.compile.worker import (
    SCHEMA_DDL, build_scope_meta, group_into_threads, ingest, embed_new,
    parse_csv, parse_days,
)


GRAPH_REFRESH_THRESHOLD = 20


def parse_optional_int_metadata(value: object, key: str) -> int | None:
    """Parse an optional integer stored in database metadata.

    Older databases may carry the string representation of Python ``None``.
    Treat that (and the other empty forms) as an unset value while making
    genuinely corrupted metadata actionable instead of silently ignoring it.
    """
    if value is None:
        return None
    if isinstance(value, str):
        normalized = value.strip()
        if not normalized or normalized.lower() in {'none', 'null'}:
            return None
        try:
            return int(normalized)
        except ValueError as exc:
            raise ValueError(
                f"Invalid {key} metadata {value!r}: expected an integer "
                "or an empty/null value"
            ) from exc
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    raise ValueError(
        f"Invalid {key} metadata {value!r}: expected an integer "
        "or an empty/null value"
    )


def _json_list(value: str | None) -> list[str]:
    try:
        parsed = json.loads(value or '[]')
    except (TypeError, ValueError, json.JSONDecodeError):
        return []
    return [str(item) for item in parsed if item]


def _json_object(value: str | None) -> dict[str, object]:
    try:
        parsed = json.loads(value or '{}')
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _as_timestamp(value: object) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _configured_units(tags: list[str], authors: list[str]) -> list[tuple[str, str]]:
    """Return stable, de-duplicated tag/author units."""
    units: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for kind, names in (('tag', tags), ('author', authors)):
        for name in names:
            unit = (kind, name)
            if name and unit not in seen:
                seen.add(unit)
                units.append(unit)
    return units


def _unit_token(unit: tuple[str, str]) -> str:
    return f'{unit[0]}:{unit[1]}'


def _select_scheduled_unit(db, units: list[tuple[str, str]]) -> tuple[tuple[str, str], int]:
    wanted = get_meta(db, 'devto_refresh_next_unit')
    tokens = [_unit_token(unit) for unit in units]
    index = tokens.index(wanted) if wanted in tokens else 0
    return units[index], index


def _set_meta_many(db, values: dict[str, str]) -> None:
    for key, value in values.items():
        db.execute('INSERT OR REPLACE INTO _meta (key, value) VALUES (?, ?)',
                   (key, value))


def refresh(cell_path: str, tags: list[str] | None = None,
            graph: bool = False, dry_run: bool = False,
            since_days: int | None = None,
            limit: int | None = None,
            comment_limit: int | None = None,
            include_comments: bool | None = None,
            authors: list[str] | None = None,
            scheduled: bool = False) -> dict:
    """Pull new articles and ingest into existing devto database.

    Args:
        since_days: Override cursor -- pull this many days back instead of
                    using last_pull_ts.

    Returns stats dict with counts.
    """
    db = open_cell(cell_path)

    # Ensure schema exists (idempotent)
    db.executescript(SCHEMA_DDL)

    # The global cursor is a legacy seed. Per-unit cursors keep scheduled
    # scopes independent, so one unit cannot advance another's watermark.
    if since_days is not None:
        last_pull_ts = int(time.time()) - (since_days * 86400)
    else:
        last_pull_ts = _as_timestamp(get_meta(db, 'last_pull_ts'))

    stored_tags = _json_list(get_meta(db, 'tags'))
    stored_authors = _json_list(get_meta(db, 'authors'))
    requested_tags = [str(tag) for tag in (tags or stored_tags) if tag]
    requested_authors = [str(author) for author in (
        authors if authors is not None else stored_authors) if author]
    # Scheduled refreshes use only persisted configuration, not an ad-hoc
    # caller argument or prior ingested data.
    active_tags = stored_tags if scheduled else requested_tags
    active_authors = stored_authors if scheduled else requested_authors
    units = _configured_units(active_tags, active_authors)
    if not units:
        db.close()
        return {'error': 'no_work_units', 'refresh_pending': 0}
    tag_cursors = _json_object(get_meta(db, 'tag_cursors'))
    author_cursors = _json_object(get_meta(db, 'author_cursors'))
    selected_index = None
    if scheduled:
        selected_unit, selected_index = _select_scheduled_unit(db, units)
        units_to_run = [selected_unit]
    else:
        units_to_run = units

    if limit is None:
        stored_limit = get_meta(db, 'tag_limit')
        limit = parse_optional_int_metadata(stored_limit, 'tag_limit')
    if comment_limit is None:
        stored_comment_limit = get_meta(db, 'comment_limit')
        comment_limit = parse_optional_int_metadata(
            stored_comment_limit, 'comment_limit')
    if include_comments is None:
        include_comments = get_meta(db, 'include_comments') != '0'

    after_dt = datetime.fromtimestamp(last_pull_ts, tz=timezone.utc) if last_pull_ts else None
    print(f"Cell: {cell_path}")
    print(f"Work units: {', '.join(_unit_token(unit) for unit in units_to_run)}")
    if limit:
        print(f"Limit: {limit} articles per tag/author")
    if not include_comments:
        print("Comments: disabled")
    elif comment_limit is not None:
        print(f"Comments: max {comment_limit} per article")
    print(f"Last pull: {after_dt.isoformat() if after_dt else 'never'}")
    print()

    if dry_run:
        print("Dry run -- checking for new data...")
        for kind, name in units_to_run:
            cursors = tag_cursors if kind == 'tag' else author_cursors
            after_ts = last_pull_ts if since_days is not None else _as_timestamp(
                cursors.get(name, last_pull_ts))
            pull = pull_articles if kind == 'tag' else pull_articles_by_author
            articles = pull(name, after_ts=after_ts, quiet=True, limit=limit)
            print(f"  {kind}={name}: {len(articles)} articles available")
        db.close()
        stats = {'dry_run': True}
        if scheduled:
            stats['refresh_pending'] = max(0, len(units) - 1)
        return stats

    # Pull articles per tag (deduplicate by article ID)
    seen_ids = set()
    all_articles = []
    comments_map = {}

    total_author_articles = 0
    for kind, name in units_to_run:
        print(f"{'=' * 50}\n{kind.title()}: {name}\n{'=' * 50}")
        cursors = tag_cursors if kind == 'tag' else author_cursors
        after_ts = last_pull_ts if since_days is not None else _as_timestamp(
            cursors.get(name, last_pull_ts))
        pull = pull_articles if kind == 'tag' else pull_articles_by_author
        articles = pull(name, after_ts=after_ts, limit=limit)
        if kind == 'author':
            total_author_articles += len(articles)
        for article in articles:
            aid = article['id']
            if aid in seen_ids:
                continue
            seen_ids.add(aid)
            all_articles.append(article)
            if include_comments and article.get('num_comments', 0) > 0:
                article_comments = pull_comments(aid, limit=comment_limit)
                if article_comments:
                    comments_map[aid] = article_comments
        if articles:
            cursors[name] = max(_as_timestamp(cursors.get(name)),
                                max(_as_timestamp(a.get('created_utc')) for a in articles))

    sources = chunks = embedded = 0
    if all_articles:
        sources, chunks = ingest(group_into_threads(all_articles, comments_map), db)
        print(f"\n  Ingested: {sources} sources, {chunks} chunks "
              f"(incl. {total_author_articles} from authors)")
        if chunks:
            print(f"\nEmbedding {chunks} new chunks...")
            embedded = embed_new(db)
            print(f"Embedded: {embedded}")
    else:
        print("\nNo new articles found.")

    # A scheduler must stay bounded even if a caller requests a graph rebuild.
    if not scheduled and (graph or sources >= GRAPH_REFRESH_THRESHOLD):
        import subprocess
        print("Rebuilding similarity graph...")
        subprocess.run([sys.executable, '-m', 'flex.manage.meditate',
                        '--cell', cell_path], check=True)

    stored_since_days = get_meta(db, 'since_days')
    scope_since_days = (
        since_days if since_days is not None
        else int(stored_since_days) if stored_since_days else 0
    )
    metadata = {
        'tag_cursors': json.dumps(tag_cursors, sort_keys=True),
        'author_cursors': json.dumps(author_cursors, sort_keys=True),
        'last_pull_at': datetime.now(timezone.utc).isoformat(),
        'tags': json.dumps(stored_tags),
        'authors': json.dumps(stored_authors),
        'tag_limit': '' if limit is None else str(limit),
        'comment_limit': ('0' if not include_comments else
                          ('' if comment_limit is None else str(comment_limit))),
        'include_comments': '1' if include_comments else '0',
        'scope': json.dumps(build_scope_meta(
            active_tags, active_authors, scope_since_days, limit, comment_limit,
            include_comments,
        )),
    }
    if since_days is not None:
        metadata['since_days'] = str(since_days)
    # Preserve manual global-cursor behavior. Scheduled runs intentionally do
    # not change this legacy seed while other units remain untouched.
    if not scheduled:
        max_ts = db.execute("SELECT MAX(timestamp) FROM _raw_chunks").fetchone()[0] or 0
        metadata['last_pull_ts'] = str(max_ts)
    if scheduled and selected_index is not None:
        metadata['devto_refresh_next_unit'] = _unit_token(
            units[(selected_index + 1) % len(units)])

    # Regenerate views
    from flex.views import regenerate_views, install_views
    views_dir = Path(__file__).parent.parent / 'stock' / 'views'
    if views_dir.exists():
        install_views(db, views_dir)
    regenerate_views(db)

    # Log
    log_op(db, 'devto_refresh', '_raw_chunks',
           params={'tags': active_tags, 'authors': active_authors,
                   'sources': sources,
                   'chunks': chunks, 'embedded': embedded,
                   'author_articles': total_author_articles,
                   'after_ts': last_pull_ts, 'scheduled': scheduled},
           rows_affected=chunks,
           source='devto/compile/refresh.py')
    _set_meta_many(db, metadata)
    db.commit()

    stats = {
        'sources': sources,
        'chunks': chunks,
        'embedded': embedded,
    }
    if scheduled:
        stats['refresh_pending'] = max(0, len(units) - 1)

    print(f"\nRefresh complete: {sources} sources, {chunks} chunks, "
          f"{embedded} embedded")
    db.close()
    return stats


def main():
    parser = argparse.ArgumentParser(
        description='Incremental refresh for Dev.to Flex databases')
    parser.add_argument('--cell', default='devto',
                        help='Database name (default: devto)')
    parser.add_argument('--tags', default=None,
                        help='Comma-separated tags (auto-detected from database)')
    parser.add_argument('--authors', default=None,
                        help='Comma-separated Dev.to usernames')
    parser.add_argument('--since', default=None, type=str,
                        help='Pull this many days back (e.g. 30d, 7d). '
                             'Overrides stored cursor.')
    parser.add_argument('--limit', type=int, default=None,
                        help='Max articles per tag or author')
    parser.add_argument('--comment-limit', type=int, default=None,
                        help='Max comments per article; use 0 to skip comments')
    parser.add_argument('--no-comments', action='store_true',
                        help='Do not fetch article comments')
    parser.add_argument('--graph', action='store_true',
                        help='Force graph rebuild')
    parser.add_argument('--dry-run', action='store_true',
                        help='Check for new data without ingesting')
    args = parser.parse_args()

    # Resolve database path
    from flex.registry import resolve_cell
    cell_path = resolve_cell(args.cell)
    if not cell_path:
        print(f"Database '{args.cell}' not found in registry.")
        sys.exit(1)

    tag_list = parse_csv(args.tags) if args.tags else None
    author_list = parse_csv(args.authors) if args.authors else None

    # Parse --since (e.g. "30d" -> 30)
    since_days = None
    if args.since:
        since_days = parse_days(args.since)

    include_comments = None
    if args.no_comments or args.comment_limit == 0:
        include_comments = False

    refresh(str(cell_path), tags=tag_list, graph=args.graph,
            dry_run=args.dry_run, since_days=since_days,
            limit=args.limit, comment_limit=args.comment_limit,
            include_comments=include_comments, authors=author_list)


if __name__ == '__main__':
    main()
