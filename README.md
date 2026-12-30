# flex labs

Experimental modules and skills for [flex](https://github.com/damiandelmas/flex)
— the SQLite knowledge and memory engine for AI agents.

**The contract, in one line:** everything here works for us, installs over a
stable flex, and may change or break without notice. Issues and field reports
are the whole point. No support promise.

## How labs relates to flex

```
CORE        ships in the flex wheel — actively developed
BETA   ships in the wheel — CI-tested, issue-driven fixes
LABS        this repo — install over the wheel, experimental
```

Labs is where things earn their way into the wheel. The graduation bar is
real-world execution: a labs module that accumulates field reports and passes
the cold-start test matrix moves to the community tier in a flex release.

## Install

Requires flex 0.60.0 or later:

```bash
curl -fsSL https://getflex.dev/install.sh | sh      # Mac and Linux
irm https://getflex.dev/install.ps1 | iex           # Windows, in PowerShell
```

A labs module is a folder that flex copies into `~/.flex/modules/`:

```bash
git clone https://github.com/damiandelmas/flex-labs
cd flex-labs
flex module install modules/devto          # --editable links it instead, --force replaces it
flex init --module devto --tags python,ai

flex module install modules/agents/aider   # agent modules live under modules/agents/
flex init --module aider
```

Skills are copied to your agent's skills directory:

```bash
cp -r skills/flex-arxiv ~/.claude/skills/
```

Ask a database in a terminal with `flexsql devto "@orient"`; an agent asks with
the `flex` tool, parameters `database` and `query`.

Run `flex setup` once before adding a source. Each source is told what to
collect, and an existing database is never replaced.

## What's here

### modules/

| module | what it indexes | one-liner |
|---|---|---|
| `arxiv` | arXiv papers by search or by id, in sections (no auth) | `flex init --module arxiv --arxiv-query "all:retrieval augmented generation"` |
| `devto` | Dev.to articles + comments by tag/author (no auth) | `flex init --module devto --tags python,ai` |
| `github` | GitHub issues + comments across the repositories you name (no auth needed, a token raises the limit) | `flex init --module github --github-repos owner/repo` |
| `hn` | Hacker News stories + comments by search (no auth) | `flex init --module hn --hn-queries "claude code,mcp server"` |
| `lobsters` | lobste.rs stories + comments by tag (no auth) | `flex init --module lobsters --lobsters-tags programming,ai` |
| `skills` | a catalogue of AI tools on GitHub: MCP servers, skills, agents, plugins | `flex init --module tools --tools-queries "topic:sqlite" --tools-refresh` |
| `goose` | Goose sessions — programmable memory for Goose | `flex init --module goose` |
| `deepseek` | DeepSeek Harness sessions — programmable memory for DeepSeek Harness | `flex init --module deepseek` |
| `agents/aider` | Aider chat histories — programmable memory for Aider | `flex init --module aider` |
| `agents/opencode` | OpenCode stable/v2 canonical SQLite sessions — programmable memory for OpenCode | `flex init --module opencode` |
| `agents/gemini` | Gemini CLI chat sessions — programmable memory for Gemini CLI | `flex init --module gemini` |

Reddit is not here yet: the public archive that it reads does not answer at the moment. It follows once that is back.

`flexsql NAME "@orient"` shows a database's views and saved queries. It does not
include the module's own notes, which are in `modules/NAME/stock/instructions.md`
and, where there is one, its skill. Known gaps are documented per module — read
them; they're honest.

### skills/

| skill | what it does |
|---|---|
| `flex-topology` | standup-style map of your recent work — workstreams, hubs, what's hot, what went quiet — mined from your own coding-agent sessions |
| `flex-archeology` | project history reconstruction from session evidence: file lineage, workstream recovery, artifact genealogy |
| `flex-digest` | coworker-style standup of recent agent activity — inventory, file hotspots, delegations, open loops — four queries + synthesis |
| `flex-arxiv` | search the papers that `arxiv` indexed |
| `flex-sessions-goose` | search the sessions that `goose` indexed |
| `flex-github` | search the issues that `github` indexed |
| `flex-hn` | search the Hacker News that `hn` indexed |
| `flex-sessions-deepseek` | search the sessions that `deepseek` indexed |

The first three expect `claude_code` and/or `codex` databases (the flex coding-agent install); the others expect their module's.

## Tests

```bash
pytest        # with the Python that flex is installed in; modules are read from this checkout
```

## Reporting

Open an issue with: the command you ran, what you expected, what happened, and
`flex health` output. A failed experiment reported well is a contribution.

## License

MIT, same as flex core.
