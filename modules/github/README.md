# Flex GitHub Module

Public source module for GitHub Issues. It compiles issues and comments into a
SQLite Flex database with `posts`, `issues`, `@open-issues`, `@reply-targets`, and
the general `@orient` surface.

```bash
flex module install modules/github
flex init --module github --github-repos owner/repo
flexsql github "@orient"
flexsql github "@open-issues days=30"
```

Authentication is optional for public repositories. Set `GITHUB_TOKEN` or run
`gh auth login` for higher API limits; otherwise the module uses unauthenticated
public REST requests with small default install limits.
