"""Hacker News install hook."""

from __future__ import annotations

import sys


CLI_NAME = "hn"
MODULE_SUMMARY = "index public Hacker News stories and comments via Algolia, no API key"

MODULE = {
    "cell_type": "hn",
    "maturity": "public",
    "license_intent": "MIT-compatible public module",
    "release_posture": "public",
    "description": "Public Hacker News stories and comments. Each source is a story thread, and chunks are the story plus comments.",
    "default_cell_name": "hn",
    "refresh_module": "flex.modules.hn.compile.refresh",
    "views_from": ("hn",),
    "presets_from": ("hn",),
    "instructions_from": ("hn",),
    "query_examples": ("@orient", "@me days=30", "SELECT title, score FROM threads ORDER BY score DESC LIMIT 20"),
}


def register_args(parser) -> None:
    existing = {opt for action in parser._actions for opt in action.option_strings}
    if "--hn-cell" not in existing:
        parser.add_argument("--hn-cell", default="hn", help="HN database name")
    if "--hn-queries" not in existing:
        parser.add_argument(
            "--hn-queries",
            default=None,
            help="Comma-separated HN search queries (required)",
        )
    if "--hn-since" not in existing:
        parser.add_argument("--hn-since", default="7d", help="HN lookback window")
    if "--hn-authors" not in existing:
        parser.add_argument(
            "--hn-authors",
            default=None,
            help="Comma-separated HN usernames for the @me preset",
        )
    if "--hn-max-stories" not in existing:
        parser.add_argument(
            "--hn-max-stories",
            type=int,
            default=25,
            help="Maximum stories to ingest during init",
        )
    if "--hn-max-comments-per-story" not in existing:
        parser.add_argument(
            "--hn-max-comments-per-story",
            type=int,
            default=20,
            help="Maximum comments to ingest per story during init",
        )
    if "--hn-max-pages" not in existing:
        parser.add_argument(
            "--hn-max-pages",
            type=int,
            default=1,
            help="Maximum Algolia pages per API call during init",
        )
    if "--hn-hits-per-page" not in existing:
        parser.add_argument(
            "--hn-hits-per-page",
            type=int,
            default=25,
            help="Algolia hitsPerPage during init",
        )
    if "--hn-no-comments" not in existing:
        parser.add_argument(
            "--hn-no-comments",
            action="store_true",
            help="Only ingest HN story chunks during init",
        )
    if "--hn-graph" not in existing:
        parser.add_argument("--hn-graph", action="store_true", help="Build graph after HN init")


def flex_is_set_up() -> bool:
    """Whether `flex setup` has run here: its services or its tool are in place, or something else runs them."""
    from flex.cli import _runtime_setup_enabled
    from flex.setup_steps import _entries, _tool_connected

    return not _runtime_setup_enabled() or bool(_entries()) or _tool_connected()


def run(args, console) -> None:
    if not flex_is_set_up():
        console.print("run flex setup first")
        return
    from rich.panel import Panel
    from rich.text import Text

    from flex.modules.hn.compile.worker import database_for

    cell = getattr(args, "hn_cell", None) or MODULE["default_cell_name"]
    queries = (getattr(args, "hn_queries", None) or "").strip()
    if not queries:
        raise SystemExit('hn: name what to search for, for example --hn-queries "rust,sqlite"')
    database_for(cell, instead="Use another name with --hn-cell")
    argv = [
        "hn-worker",
        "--cell",
        cell,
        "--queries",
        queries,
        "--since",
        getattr(args, "hn_since", None) or "7d",
        "--max-stories",
        str(getattr(args, "hn_max_stories", 25)),
        "--max-comments-per-story",
        str(getattr(args, "hn_max_comments_per_story", 20)),
        "--max-pages",
        str(getattr(args, "hn_max_pages", 1)),
        "--hits-per-page",
        str(getattr(args, "hn_hits_per_page", 25)),
        "--description",
        MODULE["description"],
    ]
    if getattr(args, "hn_authors", None):
        argv.extend(["--authors", args.hn_authors])
    if getattr(args, "hn_no_comments", False):
        argv.append("--no-comments")
    if getattr(args, "hn_graph", False):
        argv.append("--graph")

    console.print("  HN source           [green]public Algolia API, no credentials[/green]")
    console.print(f"  HN database         [bold]{cell}[/bold]")
    # In this process: flex finds a module from outside its package only after looking for it.
    from flex.modules.hn.compile import worker

    original_argv = sys.argv
    try:
        sys.argv = argv
        worker.main()
    finally:
        sys.argv = original_argv

    panel_content = Text()
    panel_content.append("Flex is ready.\n\n", style="cyan")
    panel_content.append("Hacker News database      ", style="")
    panel_content.append(f"{cell}\n\n", style="green")
    panel_content.append("  flexsql ", style="bold")
    panel_content.append(f"{cell} ", style="bold green")
    panel_content.append('"@orient"\n', style="bold")
    panel_content.append("  flexsql ", style="bold")
    panel_content.append(f"{cell} ", style="bold green")
    panel_content.append('"SELECT title, score FROM threads ORDER BY score DESC LIMIT 20"\n', style="bold")
    console.print(Panel(panel_content, padding=(1, 2), highlight=False))
    console.print()
