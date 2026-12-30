---
name: flex:github
description: Search indexed GitHub issues and comments in the github database with the flex tool. Use when the user asks about open or closed issues, bug reports, feature requests, discussion threads, reply targets, or semantic search over issue trackers across configured repos.
allowed-tools:
  - mcp__flex__flex
user-invocable: true
argument-hint: "Repo/issue/topic, e.g. 'open issues in owner/repo', 'thread for issue 42', 'semantic search memory leak reports'"
---

# flex:github

Flex indexes GitHub issues and comments in the `github` database, refreshed on a
bounded schedule. Each source is one issue; each chunk is the issue body or one
comment. It has `issues` (one row per issue) and `posts` (one row per body or
comment) views. Use this skill for issue triage, thread drilldown, engagement
patterns, reply targets, and semantic search over problem reports.

Query with the `flex` tool, parameters `database` and `query`, or in a terminal
with `flexsql github "..."`. First run `@orient` unless this database was already
oriented in the current turn, then use its views and saved queries
(`@open-issues`, `@reply-targets`). Every query is SQL or an `@preset`; wrap
plain text in `keyword()` or `vec_ops()`. A `vec_ops()` search of everything, or
with `diverse`, needs `pool:N`. Without a token GitHub allows 60 requests an hour.
