# Flex Hacker News Module

The HN module creates a public no-auth Flex database from Hacker News stories and comments via the Algolia HN Search API.

```bash
flex module install modules/hn
flex setup            # once
flex init --module hn --hn-queries "rust,sqlite"
```

`--hn-queries` is required, and a database name that exists is refused.

Small smoke run:

```bash
flex init --module hn --hn-queries sqlite --hn-since 1d --hn-max-stories 1 --hn-max-comments-per-story 0 --hn-max-pages 1 --hn-hits-per-page 1
```

The database registers as `hn`, installs the `chunks` and `threads` views, and installs HN presets.
```bash
flexsql hn "@orient"
flexsql hn "SELECT title, score FROM threads ORDER BY score DESC LIMIT 20"
```
