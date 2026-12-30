---
name: flex:arxiv
description: Search indexed arXiv papers in the arxiv database with the flex tool. Use when the user asks for literature surveys, paper sections, hub papers, concept lineage, category- or date-scoped research, or semantic search over the installed arXiv corpus.
allowed-tools:
  - mcp__flex__flex
user-invocable: true
argument-hint: "Paper/concept/category, e.g. 'sections of 2004.12832', 'cs.IR papers last 90 days', 'semantic search retrieval augmentation'"
---

# flex:arxiv

Flex indexes arXiv papers in the `arxiv` database, pulled from the public arXiv
API when it is set up or refreshed, not when it is queried. It has papers/chunks
views, sources and graph columns (hubs, bridges, communities). Use this skill for
paper sections, abstracts, literature surveys, concept lineage, and hub discovery.

Query with the `flex` tool, parameters `database` and `query`, or in a terminal
with `flexsql arxiv "..."`. First run `@orient` unless this database was already
oriented in the current turn, then use its views and saved queries
(`@landscape` for corpus shape, `@bridges`, `@genealogy concept=...`). Every
query is SQL or an `@preset`; wrap plain text in `keyword()` or `vec_ops()`,
pushing scope into the pre-filter. A `vec_ops()` search of everything, or with
`diverse`, needs `pool:N`.
