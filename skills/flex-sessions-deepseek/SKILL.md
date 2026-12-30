---
name: flex:sessions:deepseek
description: Compatibility alias for DeepSeek Harness session history. Route turns, tools, files, failures, and native event recovery through the shared Flex sessions contract.
allowed-tools:
  - mcp__flex__flex
---

# flex:sessions:deepseek

Query DeepSeek Harness sessions in the `deepseek` database with the `flex` tool,
parameters `database` and `query`, or `flexsql deepseek "..."`. Start with
`@orient`, then use `@digest`, `@story session=<id>`, `@file path=<fragment>`,
`@full id=<chunk-id>`, `keyword()` and `vec_ops()`.

Every native event, including request headers, streaming chunks, policy changes
and terminal events, is in `_types_deepseek_event`; session, model and provider
facts are in `_types_deepseek_session`. Use those when the shared views cannot
name a DeepSeek event.
