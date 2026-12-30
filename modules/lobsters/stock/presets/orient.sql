-- @name: orient
-- @description: Lobsters database orientation - shape, views, presets, samples
-- @multi: true

-- @query: now
SELECT datetime('now', 'localtime') AS now,
       'UTC' || printf('%+d', cast((julianday('now','localtime') - julianday('now')) * 24 as integer)) AS timezone;

-- @query: about
SELECT value AS description FROM _meta WHERE key = 'description';

-- @query: shape
SELECT 'chunks' AS what, COUNT(*) AS n FROM _raw_chunks
UNION ALL
SELECT 'sources', COUNT(*) FROM _raw_sources;

-- @query: query_surface
SELECT 'view' AS kind, m.name AS name, GROUP_CONCAT(p.name, ', ') AS columns, '' AS note
FROM sqlite_master m, pragma_table_info(m.name) p
WHERE m.type = 'view'
GROUP BY m.name
UNION ALL
SELECT 'table_function', 'vec_ops table source', 'id, score', 'Semantic retrieval after FROM/JOIN'
UNION ALL
SELECT 'table_function', 'keyword table source', 'id, rank, snippet', 'FTS5 keyword retrieval after FROM/JOIN'
UNION ALL
SELECT 'function', 'llm_embed_generate', 'text -> float32[768]', 'Embed a question in SQL: vec_slice(llm_embed_generate(''search_query: '' || :q), 0, 256). Compute once in a MATERIALIZED CTE.'
WHERE EXISTS (SELECT 1 FROM pragma_function_list WHERE name = 'llm_embed_generate')
UNION ALL
SELECT 'function', 'vec_distance_cosine / vec_distance_l2', 'distance', 'Exact semantic scoring over _raw_chunks.embedding (768 float32; score at 256 with vec_slice). score = 1 - vec_distance_cosine(...).'
WHERE EXISTS (SELECT 1 FROM pragma_function_list WHERE name = 'vec_distance_cosine')
UNION ALL
SELECT 'table_function', 'chunks_fts', 'rowid, content', 'FTS5 index over _raw_chunks (rowid = _raw_chunks.rowid). chunks_fts MATCH ''term'' or ''"exact phrase"''; bm25(chunks_fts) ascending is best.'
ORDER BY kind, name;

-- @query: presets
SELECT name, description, params FROM _presets ORDER BY name;

-- @query: sample
SELECT type, title, author, substr(content, 1, 180) AS preview
FROM chunks
WHERE length(content) > 40
ORDER BY RANDOM()
LIMIT 3;
