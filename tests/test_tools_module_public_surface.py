import argparse
import json
import os
import sqlite3
import subprocess
import sys

import pytest


pytestmark = pytest.mark.unit


def test_tools_module_spec_names_public_surface():
    from flex.modules.specs import discover_install_modules, module_spec_for
    from flex.modules.skills import install

    assert "tools" in discover_install_modules()
    assert install.CLI_NAME == "tools"
    assert install.MODULE["cell_type"] == "tools"
    assert module_spec_for("tools")["views_from"] == ("skills",)
    assert install.MODULE["views_from"] == ("skills",)
    assert install.MODULE["presets_from"] == ("skills",)
    assert install.MODULE["instructions_from"] == ("skills",)
    assert install.MODULE["refresh_module"] == "flex.modules.skills.compile.refresh"


def test_tools_init_bootstrap_registers_orientable_cell(tmp_path):
    env = os.environ.copy()
    env["FLEX_HOME"] = str(tmp_path / "flex-home")
    code = r"""
import argparse
import json
import sqlite3

from rich.console import Console

from flex.modules.specs import discover_install_modules
discover_install_modules()

from flex.modules.skills import install
from flex.registry import resolve_cell, list_cells
from flex.mcp_server import _execute_cell_query
from flex.retrieve.presets import PresetLoader

args = argparse.Namespace(tools_cell="tools", tools_refresh=False, tools_queries="topic:sqlite")
console = Console(file=open("/dev/null", "w"))
install.run(args, console)

path = resolve_cell("tools")
db = sqlite3.connect(str(path))
db.row_factory = sqlite3.Row
orient = _execute_cell_query("tools", "@orient")

print(json.dumps({
    "path": str(path),
    "registry": [
        {k: cell.get(k) for k in ("name", "cell_type", "lifecycle", "refresh_module")}
        for cell in list_cells()
        if cell["name"] == "tools"
    ],
    "views": [
        row[0] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='view' ORDER BY name"
        ).fetchall()
    ],
    "presets": [
        name for name in PresetLoader(db, cell_name="tools").list_presets()
    ],
    "preset_count": db.execute("SELECT COUNT(*) FROM _presets").fetchone()[0],
    "tool_columns": [
        row[1] for row in db.execute("PRAGMA table_info(tools)").fetchall()
    ],
    "advertised_query_compiles": db.execute(
        "SELECT is_mcp, tool_class FROM tools LIMIT 0"
    ).description is not None,
    "orient_has_docs": "Tools Cell Instructions" in orient or "cell_docs" in orient,
    "orient_has_surface": "tools" in orient,
}))
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=os.getcwd(),
        env=env,
        text=True,
        capture_output=True,
        check=True,
    )
    payload = json.loads(result.stdout)

    assert payload["registry"] == [{
        "name": "tools",
        "cell_type": "tools",
        "lifecycle": "refresh",
        "refresh_module": "flex.modules.skills.compile.refresh",
    }]
    assert {"tools", "docs", "skills"}.issubset(set(payload["views"]))
    assert "orient" in payload["presets"]
    assert payload["preset_count"] > 0
    assert "is_mcp" in payload["tool_columns"]
    assert payload["advertised_query_compiles"] is True
    # Instructions live in skills; orient no longer mounts _flex_docs.
    assert payload["orient_has_docs"] is False
    assert payload["orient_has_surface"] is True
