# Flex Lobsters Module

Indexes public Lobsters stories and comments into a Flex database. The module uses
the public JSON endpoints on `lobste.rs`; no API key or account is required.

## Install

From a checkout or released module folder:

```bash
flex module install modules/lobsters
flex init --module lobsters --lobsters-tags rust,databases --lobsters-limit 5
```

For active development, use:

```bash
flex module install modules/lobsters --editable --force
```

Run `flex setup` once first. `--lobsters-tags` is required, and a database name
that exists is refused.

## Query

```bash
flexsql lobsters "@orient"
flexsql lobsters "@recent"
flexsql lobsters "@top"
flexsql lobsters "@tag tag=python"
```

The primary view is `chunks`. It exposes `type` (`story` or `comment`), thread
metadata, author, score, depth, parent id, tags, and graph columns when graph
enrichment has been built. `threads` is the story-level surface.

## Refresh

```bash
python -m flex.refresh --databases lobsters
python -m flex.refresh --databases lobsters --dry-run
python -m flex.refresh --databases lobsters --since 7d
```

Registry installs use `lifecycle='refresh'` and
`refresh_module='flex.modules.lobsters.compile.refresh'`.
