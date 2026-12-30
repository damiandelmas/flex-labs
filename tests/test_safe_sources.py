"""What no source may do: replace a database, start a service or edit settings, ignore a site's limit, or bring its own interests."""

import argparse
import contextlib
import email.message
import importlib
import io
import json
import sqlite3
import sys
import types
import urllib.error
import urllib.request

import pytest
from rich.console import Console

import flex.cli
import flex.registry as registry
import flex.setup_search
from flex.core import open_cell

pytestmark = pytest.mark.unit


def module(name):
    return importlib.import_module(f"flex.modules.{name}")


# name of the module: (kind of its database, flag that names it, flags that say what to collect)
SETUPS = {
    "devto": ("devto", "--name", ["--tags", "python"]),
    "github": ("github", "--github-cell", ["--github-repos", "owner/repo"]),
    "hn": ("hn", "--hn-cell", ["--hn-queries", "sqlite"]),
    "lobsters": ("lobsters", "--lobsters-cell", ["--lobsters-tags", "databases"]),
    "skills": ("tools", "--tools-cell", ["--tools-queries", "topic:sqlite"]),
    "arxiv": ("arxiv", "--arxiv-cell", ["--arxiv-query", "all:databases"]),
    "goose": ("goose", "--name", []),
    "deepseek": ("deepseek", "--name", []),
}
WORKERS = {
    "devto": ["--tags", "python"],
    "github": ["--repos", "owner/repo"],
    "hn": ["--queries", "sqlite"],
    "lobsters": ["--tags", "databases"],
    "skills": ["--awesome", "owner/list"],
    "arxiv": ["--queries", "all:databases"],
}
PULLS = {
    "devto.compile.forem_api": ["pull_articles", "pull_articles_by_author"],
    "github.compile.github_api": ["pull_issues"],
    "hn.compile.algolia": ["pull_stories"],
    "lobsters.compile.lobsters_api": ["pull_stories_with_comments"],
    "arxiv.compile.arxiv_api": ["pull_papers"],
}


@pytest.fixture(autouse=True)
def alone(tmp_path, monkeypatch):
    """A flex folder of the test's own, and no way out to a site."""
    home = tmp_path / ".flex"
    home.mkdir()
    monkeypatch.setattr(registry, "FLEX_HOME", home)
    monkeypatch.setattr(registry, "CELLS_DIR", home / "cells")
    monkeypatch.setattr(registry, "REGISTRY_DB", home / "registry.db")
    monkeypatch.setenv("FLEX_HOME", str(home))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    monkeypatch.chdir(tmp_path)
    (tmp_path / "corpus").mkdir()
    (tmp_path / "corpus" / "posts.jsonl").write_text(json.dumps(
        {"id": "p1", "title": "a post", "selftext": "text", "author": "someone", "created_utc": 1700000000}) + "\n")

    def offline(*args, **kwargs):
        raise AssertionError("a test reached for a site")

    monkeypatch.setattr(urllib.request, "urlopen", offline)
    monkeypatch.setattr("flex.compile.embed.embed_new", lambda *a, **k: 0)
    monkeypatch.setattr(module("github.compile.github_api"), "_get_token", lambda: None)


def existing(name, kind):
    """A registered database with something in it, and its bytes."""
    registry.CELLS_DIR.mkdir(parents=True, exist_ok=True)
    path = registry.CELLS_DIR / f"{name}.db"
    with contextlib.closing(open_cell(str(path))) as db:
        db.execute("CREATE TABLE _meta (key TEXT PRIMARY KEY, value TEXT)")
        db.execute("INSERT INTO _meta VALUES ('cell_type', ?)", (kind,))
        db.execute("CREATE TABLE mine (x TEXT)")
        db.execute("INSERT INTO mine VALUES ('kept')")
        db.commit()
    registry.register_cell(name=name, path=path, cell_type=kind, description="mine")
    return path, path.read_bytes()


def set_up(name, database, tmp_path, what=None):
    kind, flag, collect = SETUPS[name]
    install = module(f"{name}.install")
    parser = argparse.ArgumentParser()
    install.register_args(parser)
    argv = [flag, database, *(collect if what is None else what)]
    if name == "goose":
        from test_goose_public_surface import _fixture_goose_db

        _fixture_goose_db(tmp_path / "sessions.db")
        argv += ["--goose-db", str(tmp_path / "sessions.db")]
    if name == "deepseek":
        (tmp_path / "dsh").mkdir()
        argv += ["--dsh-dir", str(tmp_path / "dsh")]
    args = parser.parse_known_args(argv)[0]     # so that older code without a flag still runs
    args._model_ok = False
    out = io.StringIO()
    install.run(args, Console(file=out, width=200))
    return out.getvalue()


def worker(name, monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", [f"{name}-worker", *argv])
    module(f"{name}.compile.worker").main()


@pytest.fixture
def empty_sites(monkeypatch):
    for where, names in PULLS.items():
        for name in names:
            monkeypatch.setattr(module(where), name, lambda *a, **k: [])


# ── An existing database ─────────────────────────────────────────────────


@pytest.mark.parametrize("name", [n for n in SETUPS if n != "devto"])
def test_setup_leaves_an_existing_database_alone(name, tmp_path, empty_sites):
    path, before = existing("held", SETUPS[name][0])
    row = registry.get_cell_metadata("held")
    stopped = ""
    try:
        set_up(name, "held", tmp_path)
    except SystemExit as said:
        stopped = str(said)
    assert path.read_bytes() == before
    assert registry.get_cell_metadata("held") == row
    assert "already exists" in stopped


def test_devto_setup_leaves_another_kind_of_database_alone(tmp_path, empty_sites):
    path, before = existing("held", "hn")
    with pytest.raises(SystemExit, match="does not hold devto"):
        set_up("devto", "held", tmp_path)
    assert path.read_bytes() == before


def test_devto_second_setup_adds(tmp_path, empty_sites):
    set_up("devto", "d", tmp_path, ["--tags", "python"])
    path = registry.resolve_cell("d")
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.execute("INSERT INTO _raw_chunks (id, content) VALUES ('mine', 'kept')")
        db.execute("INSERT INTO _edges_source (chunk_id, source_id, source_type, position) VALUES ('mine', 'mine', 'devto', 0)")
        db.commit()
    set_up("devto", "d", tmp_path, ["--tags", "rust"])
    assert registry.resolve_cell("d") == path
    with contextlib.closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT content FROM _raw_chunks WHERE id = 'mine'").fetchone() == ("kept",)
        assert json.loads(db.execute("SELECT value FROM _meta WHERE key = 'tags'").fetchone()[0]) == ["python", "rust"]


@pytest.mark.parametrize("name", WORKERS)
def test_worker_without_append_leaves_an_existing_database_alone(name, monkeypatch, empty_sites):
    path, before = existing("held", SETUPS[name][0])
    stopped = ""
    try:
        worker(name, monkeypatch, "--cell", "held", *WORKERS[name])
    except SystemExit as said:
        stopped = str(said)
    assert path.exists() and path.read_bytes() == before
    assert "--append" in stopped


@pytest.mark.parametrize("name", WORKERS)
def test_worker_refuses_a_path_outside_the_databases_folder(name, tmp_path, monkeypatch, empty_sites):
    outside = tmp_path / "elsewhere.db"
    outside.write_bytes(b"someone's file")
    with pytest.raises(SystemExit, match="outside"):
        worker(name, monkeypatch, "--cell", str(outside), *WORKERS[name])
    assert outside.read_bytes() == b"someone's file"


def test_a_run_that_fails_removes_only_the_database_it_made(monkeypatch, empty_sites):
    worker("hn", monkeypatch, "--cell", "held", "--queries", "sqlite")

    def fail(*args, **kwargs):
        raise RuntimeError("broke halfway")

    monkeypatch.setattr(module("hn.compile.worker"), "ingest", fail)
    with pytest.raises(RuntimeError):
        worker("hn", monkeypatch, "--cell", "fresh", "--queries", "sqlite")
    assert not (registry.CELLS_DIR / "fresh.db").exists()
    with pytest.raises(RuntimeError):
        worker("hn", monkeypatch, "--cell", "held", "--queries", "sqlite", "--append")
    assert (registry.CELLS_DIR / "held.db").exists()


# ── Services and settings ────────────────────────────────────────────────

SERVICE_CALLS = ["_install_systemd", "_install_launchd", "_install_windows", "_patch_claude_json",
                 "_start_services_direct", "_verify_services", "_install_claude_assets"]


@pytest.fixture
def services(monkeypatch):
    """A flex that is set up and owns its services; every call that would start or edit one is recorded."""
    called = []
    monkeypatch.delenv("FLEX_RUNTIME_OWNER", raising=False)
    for name in SERVICE_CALLS:
        monkeypatch.setattr(flex.cli, name, lambda *a, _n=name, **k: called.append(_n) or (True, True), raising=False)
    monkeypatch.setattr(flex.setup_search, "install", lambda *a, **k: called.append("setup_search"))
    return called


@pytest.mark.parametrize("name", [n for n in SETUPS if n not in ("goose", "deepseek")])
def test_adding_a_source_calls_no_service_or_settings_function(name, tmp_path, services, empty_sites):
    (tmp_path / ".claude.json").write_text('{"mcpServers": {"flex": {}}}')
    set_up(name, "fresh", tmp_path)
    assert registry.resolve_cell("fresh")
    assert services == []


@pytest.mark.parametrize("name", ["hn", "lobsters"])
def test_a_source_waits_for_flex_setup(name, tmp_path, services, empty_sites):
    assert set_up(name, "fresh", tmp_path).strip() == "run flex setup first"
    assert not (registry.CELLS_DIR / "fresh.db").exists()
    assert services == []


# ── Nothing built in ─────────────────────────────────────────────────────


@pytest.mark.parametrize("name", [n for n in SETUPS if n not in ("goose", "deepseek")])
def test_setup_asks_what_to_collect(name, tmp_path, empty_sites):
    with pytest.raises(SystemExit, match="for example"):
        set_up(name, "fresh", tmp_path, what=[])
    assert not (registry.CELLS_DIR / "fresh.db").exists()


@pytest.mark.parametrize("name", list(WORKERS))
def test_worker_asks_what_to_collect(name, monkeypatch, empty_sites):
    with pytest.raises(SystemExit, match="for example"):
        worker(name, monkeypatch, "--cell", "fresh")


@pytest.mark.parametrize("name", ["devto", "github", "hn", "lobsters"])
def test_refresh_asks_for_nothing_that_is_not_stored(name):
    registry.CELLS_DIR.mkdir(parents=True, exist_ok=True)
    path = registry.CELLS_DIR / "empty.db"
    with contextlib.closing(open_cell(str(path))) as db:
        db.executescript(module(f"{name}.compile.worker").SCHEMA_DDL)
    # offline() would raise if anything were asked for
    assert "error" in module(f"{name}.compile.refresh").refresh(str(path))


def test_arxiv_expand_asks_for_its_seeds(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["expand", "--mode", "snowball"])
    with pytest.raises(SystemExit, match="for example"):
        module("arxiv.compile.expand").main()


# ── A site's limits ──────────────────────────────────────────────────────


class Reply(io.BytesIO):
    def __init__(self, body):
        super().__init__(json.dumps(body).encode())
        self.headers = email.message.Message()

    def getheaders(self):
        return []


def refuse(code=429, **headers):
    message = email.message.Message()
    for key, value in headers.items():
        message[key.replace("_", "-")] = value
    return urllib.error.HTTPError("https://site.test", code, "refused", message, io.BytesIO(b"API rate limit exceeded"))


@pytest.fixture
def site(monkeypatch):
    """Answers with what was lined up, then 429 for ever. Records what was asked and how long was waited."""
    seen = types.SimpleNamespace(asked=[], waited=[], answers=[], then=lambda: refuse(Retry_After="7"))

    def urlopen(request, *args, **kwargs):
        seen.asked.append(request.full_url)
        if len(seen.asked) > 12:
            raise AssertionError("still asking")
        if seen.answers:
            return Reply(seen.answers.pop(0))
        raise seen.then()

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setattr("time.sleep", seen.waited.append)
    return seen


def test_semantic_scholar_stops_after_three_tries_and_waits_as_told(site):
    assert module("arxiv.compile.semantic_scholar")._fetch("https://site.test/paper") is None
    assert len(site.asked) == 3
    assert site.waited == [7, 7]


@pytest.mark.parametrize("name,flag", [("devto", "--tags"), ("hn", "--queries"), ("lobsters", "--tags")])
def test_a_run_stops_asking_at_429(name, flag, site, monkeypatch):
    with contextlib.suppress(Exception):
        worker(name, monkeypatch, "--cell", "fresh", flag, "a,b,c,d,e")
    assert 1 <= len(site.asked) <= 3


@pytest.mark.parametrize("refusal", [dict(code=429, Retry_After="60"), dict(code=403, X_RateLimit_Remaining="0",
                         X_RateLimit_Reset="2000000000"), dict(code=403, Retry_After="60")])
def test_github_keeps_what_came_and_asks_no_more(refusal, site, monkeypatch, capsys):
    api = module("github.compile.github_api")
    monkeypatch.setattr(api, "rate_limited", False)
    site.answers = [[{"number": 1, "title": "kept", "repository_url": "https://api.github.com/repos/o/a"}]]
    site.then = lambda: refuse(**refusal)
    issues = api.pull_issues(repos=["o/a", "o/b", "o/c", "o/d"], queries=["x"], quiet=True)
    assert [issue["title"] for issue in issues] == ["kept"]
    assert len(site.asked) == 2
    assert "try again" in capsys.readouterr().err


@pytest.mark.parametrize("phase", ["expand_enrich", "expand_readme", "expand_skills"])
def test_a_repository_not_reached_is_not_recorded_as_not_found(phase, site, monkeypatch, capsys):
    monkeypatch.setattr(module("skills.compile.github_api"), "rate_limited", False, raising=False)
    expand = module("skills.compile.expand")
    db = sqlite3.connect(":memory:")
    db.executescript(module("skills.compile.worker").SCHEMA_DDL)
    for repo in "abc":
        db.execute("INSERT INTO _types_skills (chunk_id, chunk_type, github_owner, github_repo) VALUES (?, 'catalog', 'o', ?)",
                   (f"o/{repo}:0", repo))
        db.execute("INSERT INTO _edges_source (chunk_id, source_id) VALUES (?, ?)", (f"o/{repo}:0", f"o/{repo}"))
    site.then = lambda: refuse(403, X_RateLimit_Remaining="0", X_RateLimit_Reset="2000000000")
    with contextlib.suppress(sqlite3.OperationalError):     # the log table of a real database is not here
        getattr(expand, phase)(db)
    assert len(site.asked) == 1
    assert db.execute("SELECT COUNT(*) FROM _skills_probe_status WHERE status = 'not_found'").fetchone() == (0,)
    assert "try again" in capsys.readouterr().err


def test_arxiv_requests_are_three_seconds_apart(monkeypatch):
    api = module("arxiv.compile.arxiv_api")
    now = [100.0]
    asked = []
    clock = types.SimpleNamespace(monotonic=lambda: now[0], time=lambda: now[0],
                                  sleep=lambda seconds: now.__setitem__(0, now[0] + seconds))
    monkeypatch.setattr(api, "time", clock)
    monkeypatch.setattr(api, "_last_request", None, raising=False)

    def urlopen(request, *args, **kwargs):
        asked.append((now[0], request.full_url))
        reply = Reply("")
        reply.headers["Content-Type"] = "application/pdf"
        return reply

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    api.api_fetch({"search_query": "a"})            # a query
    api.api_fetch({"search_query": "b"})            # the next, or a refresh or an expand
    api.download_source("2001.00001", quiet=True)   # a source
    api.pull_by_ids(["2001.00001"], quiet=True)
    times = [t for t, _ in asked]
    assert len(times) == 4 and all(later - earlier >= 3 for earlier, later in zip(times, times[1:]))
    assert all(url.startswith("https://") for _, url in asked)
