"""tools install hook.

The public database name is ``tools``. The implementation package remains
``flex.modules.skills`` because the schema and compiler were originally built
around Claude skill artifacts.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


CLI_NAME = "tools"
MODULE_SUMMARY = "register the public tools catalog database"

DEFAULT_CELL_NAME = "tools"
DEFAULT_REFRESH_INTERVAL = 6 * 60 * 60

MODULE = {
    "cell_type": "tools",
    "maturity": "canonical",
    "license_intent": "MIT-compatible public source module",
    "release_posture": "public",
    "description": (
        "Public catalog of AI development tools, MCP servers, Claude Code "
        "skills, agents, hooks, commands, and plugin manifests."
    ),
    "default_cell_name": DEFAULT_CELL_NAME,
    "refresh_module": "flex.modules.skills.compile.refresh",
    "refresh_interval": DEFAULT_REFRESH_INTERVAL,
    "views_from": ("skills",),
    "presets_from": ("skills",),
    "instructions_from": ("skills",),
    "query_examples": ("@orient", "SELECT tool_name, stars FROM tools ORDER BY stars DESC LIMIT 10"),
}


def register_args(parser) -> None:
    """Register tools-specific init flags without colliding with other modules."""
    existing = {opt for action in parser._actions for opt in action.option_strings}
    if "--tools-cell" not in existing:
        parser.add_argument(
            "--tools-cell",
            default=DEFAULT_CELL_NAME,
            help="Database name for the tools catalog (--module tools only).",
        )
    if "--tools-queries" not in existing:
        parser.add_argument(
            "--tools-queries",
            default=None,
            help="Comma-separated GitHub repository searches to fill the catalog from.",
        )
    if "--tools-awesome" not in existing:
        parser.add_argument(
            "--tools-awesome",
            default=None,
            help="Comma-separated owner/repo of awesome lists to fill the catalog from.",
        )
    if "--tools-refresh" not in existing:
        parser.add_argument(
            "--tools-refresh",
            action="store_true",
            help="Run one bounded tools refresh after bootstrapping the database.",
        )


def run(args, console) -> None:
    """Bootstrap a queryable tools database without doing network work by default."""
    from flex.core import log_op, open_cell, set_meta, validate_cell
    from flex.registry import register_cell
    from flex.views import install_views, regenerate_views
    from flex.modules.skills.compile.worker import SCHEMA_DDL, database_for, half_made

    cell_name = getattr(args, "tools_cell", None) or DEFAULT_CELL_NAME
    queries = [q.strip() for q in (getattr(args, "tools_queries", None) or "").split(",") if q.strip()]
    awesome = [a.strip() for a in (getattr(args, "tools_awesome", None) or "").split(",") if a.strip()]
    if not queries and not awesome:
        raise SystemExit('tools: name what to collect, for example --tools-queries "topic:sqlite" or --tools-awesome owner/awesome-list')
    _, path, new = database_for(cell_name, instead="Use another name with --tools-cell")
    cell_path = Path(path)

    with half_made(cell_path, new):
        db = open_cell(cell_path)
        db.executescript(SCHEMA_DDL)

        now = datetime.now(timezone.utc).isoformat()
        set_meta(db, "cell_type", "tools")
        set_meta(db, "substrate", "skills")
        set_meta(db, "surface", "tools")
        set_meta(db, "implementation_module", "flex.modules.skills")
        set_meta(db, "description", MODULE["description"])
        set_meta(db, "created_at", now)
        set_meta(db, "last_pull_ts", "0")
        set_meta(db, "search_queries", json.dumps(queries))
        set_meta(db, "awesome_repos", json.dumps(awesome))
        set_meta(db, "retrieval:public_name", "tools")
        set_meta(db, "retrieval:implementation", "skills schema and compiler")

        module_root = Path(__file__).resolve().parent
        views_dir = module_root / "stock" / "views"
        if views_dir.exists():
            install_views(db, views_dir)

        regenerate_views(db)
        from flex.manage.install_presets import ensure_cell_presets
        ensure_cell_presets(db, "tools")
        validate_cell(db)

        log_op(
            db,
            "tools_init",
            "_meta",
            params={"cell": cell_name, "surface": "tools", "implementation": "skills"},
            rows_affected=1,
            source="skills/install.py",
        )
        db.commit()
        db.close()

        register_cell(
            name=cell_name,
            path=cell_path,
            cell_type="tools",
            description=MODULE["description"],
            lifecycle="refresh",
            refresh_interval=DEFAULT_REFRESH_INTERVAL,
            refresh_module=MODULE["refresh_module"],
            publish=True,
        )

    if getattr(args, "tools_refresh", False):
        from flex.modules.skills.compile.refresh import refresh

        refresh(str(cell_path), dry_run=False, modes=["search"] if queries else ["catalog"])

    console.print(f"  tools database          [green]{cell_name}[/green]")
    console.print("  query               [bold]flexsql tools \"@orient\"[/bold]")
