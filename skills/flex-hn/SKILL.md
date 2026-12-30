---
name: flex:hn
description: Compatibility alias for searching an installed Hacker News corpus database. Use only when an older prompt explicitly names flex:hn; route stories, comments, rankings, thread opinion, and semantic HN search through the flex skill with database hn.
allowed-tools:
  - mcp__flex__flex
---

# flex:hn Compatibility

This is an alias for older prompts.

Continue with the `flex` skill on the `hn` database. Run `@orient` before the
first query (the `flex` tool with database `hn`, or `flexsql hn "@orient"`),
then follow its views and saved queries.
