---
name: flex:sessions:goose
description: Compatibility alias for an installed Goose session corpus. Use only when an older prompt explicitly names flex:sessions:goose; route Goose turns, tool calls, files, provider/model metadata, and semantic history search through the flex skill with database goose.
allowed-tools:
  - mcp__flex__flex
---

# flex:sessions:goose Compatibility

This is an alias for older prompts.

Continue with the `flex` skill on the `goose` database. Run `@orient` before the
first query (the `flex` tool with database `goose`, or `flexsql goose "@orient"`).
The session skills flex ships are for Claude Code, Codex and Pi, not Goose.
