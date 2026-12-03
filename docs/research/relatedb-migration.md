# Research: migrating the graph store from Neo4j to RelateDB

Date: 2026-12-03. Status: research only; no code changed.

## Question

Can the `neo4j` service be replaced by RelateDB ("relate"), following
<https://relatedb.ai/docs/guides/migrate/from-neo4j/> (verified against relate 1.5.0),
without patching the framework (G6)?

## Short answer

- **On the pinned framework (`neo4j-agent-memory` 0.2.0): no.** Core memory modules call APOC,
  which relate does not include.
- **On 0.5.0: viable, with one known break.** APOC remains only in the graph-export queries
  (`memory_export_graph`). Vector search and vector-index creation are compatible.
- Benefit is modest (no JVM, lower memory, embedded store). Do the deferred 0.5.0 upgrade on
  Neo4j first, then rehearse on a relate copy.

## What RelateDB is

An embedded Cypher graph database, single process, single machine, following Neo4j Cypher 25.
The whole graph and its indexes are held in memory. A store is a directory or one `.rl` file.
`relate serve --bolt 7687` lets the existing Neo4j driver connect unchanged.

## Evidence: the framework

Source searched in the running `mcp` container (0.2.0) and in the PyPI sdist of 0.5.0
(downloaded, not installed). Tests and the unused `integrations/microsoft_agent` excluded.

| Item | 0.2.0 | 0.5.0 |
|------|-------|-------|
| `apoc.map.removeKeys` | 5 calls in `graph/queries`, `graph/client`, `memory/short_term`, `memory/consolidation` | 5 calls, all in `graph/queries.py` lines 734–781 (graph export, `CASE WHEN $include_embeddings ... ELSE apoc.map.removeKeys(...)`) |
| `apoc.convert.fromJsonMap` | 1 call | Docstring mention only (`memory/short_term.py:170`) |
| `db.index.vector.queryNodes` | 13 uses | Present across `graph/queries`, `memory/long_term`, `memory/reasoning`, others |
| Vector index creation | — | `CREATE VECTOR INDEX ... OPTIONS {indexConfig: {\`vector.dimensions\`: N, \`vector.similarity_function\`: 'cosine'}}` (`graph/queries.py:1194`) |
| `db.index.vector.createNodeIndex` | — | Not used |
| GDS | `microsoft_agent` integration only | Same (unused here) |

## Evidence: RelateDB docs

Pages read: migrate/from-neo4j, reference/cypher/differences-from-neo4j, reference/limitations,
reference/cypher/search, reference/cypher/overview, reference/changelog. No text addressed to AI
agents was found.

### Vector and full-text search
- `db.index.vector.queryNodes` **runs but is deprecated** (`EXPLAIN` reports it). Replacement:
  `MATCH (n:Label) SEARCH n IN (VECTOR INDEX name FOR $v LIMIT k) SCORE AS score`. `LIMIT` is required.
- Search is exact nearest-neighbour, not approximate. `hnsw.*` options are stored but unused.
- `CREATE VECTOR INDEX` with backtick-quoted `vector.dimensions` (1–4096; 384 valid) and
  `vector.similarity_function` (`cosine`/`euclidean`) is supported. The framework's 0.5.0 DDL
  matches this form.
- `db.index.vector.createNodeIndex` fails (`ProcedureNotFound`). Not used by 0.5.0.
- Cosine score range is 0–1 (1.0 same direction, 0.5 orthogonal, 0.0 opposite). Check any
  framework similarity thresholds against this.
- A query vector of the wrong length errors; a *stored* embedding of the wrong length is accepted
  silently and never returned.
- `db.index.fulltext.queryNodes` runs (deprecated, same `SEARCH` remedy). Full-text syntax is not
  Lucene: quoted phrases and `+ - !` are ignored.

### APOC
- "No APOC." No equivalent documented for `apoc.map.removeKeys` or `apoc.convert.fromJsonMap`.
- Changelog 1.4.0 runs a few APOC *write procedures* (`apoc.create.addLabels`,
  `apoc.merge.relationship`); not relevant here.

### Other limitations
- No GDS, no multiple databases (only `neo4j`/`system`), no users/roles, no clustering.
- One writing process per store (a second fails with `storage locked`). Route all writers,
  including `scripts/graph_prune.py`, through `relate serve`.
- `relate serve` has no TLS (acceptable on internal `db-net`). One Basic-auth credential.
- `relate pull` copies data over Neo4j's HTTP Query API and **does not copy vector or full-text
  indexes**; it assigns new element ids.
- No release after 1.5.0; no published roadmap.

## Impact on this stack

| Area | Impact |
|------|--------|
| `memory_export_graph` | Fails on relate (APOC) unless `include_embeddings=true`. Fixing needs a framework change (G6) or upstream fix. |
| Semantic search (llm_smoke R4) | Works via deprecated procedure; re-check thresholds and the 0.826 paraphrase score. |
| Index setup | Framework 0.5.0 DDL is compatible; indexes must be recreated after `relate pull`. |
| Element ids | Change on pull. Anything storing element ids (e.g. `graph_prune --element-id` notes) is invalidated. |
| Compose | Replace `neo4j` service; new healthcheck (no `cypher-shell`); drop APOC plugin and Browser (7474). |
| Thin delta (G6) | Unaffected if no framework patch; `check_thin_delta.sh` needs the new service/Dockerfile. |

## Recommended path

1. Do the deferred 0.5.0 framework upgrade on Neo4j as its own slice.
2. `relate pull` the graph into a copy; let the framework create indexes on startup.
3. Run `EXPLAIN` on every captured framework statement against the copy.
4. Run `scripts/llm_smoke.py` and `python3 -m memfiles.tests.e2e_gateway --scratch-store` with
   `mcp` pointed at `relate serve`.
5. Decide whether losing `memory_export_graph` is acceptable, or raise an upstream issue to make
   `removeKeys` optional.
6. Keep the `neo4j-data` volume for rollback; relate-to-Neo4j export is not documented.

## Revisit triggers
- A framework release drops `apoc.map.removeKeys` from graph export.
- RelateDB adds a map-key-removal function or APOC shim.
- RelateDB removes the deprecated `queryNodes` procedures (would break search until the framework
  moves to `SEARCH`).
