# AGENTS.md — progress log

This file tracks agent-driven progress on this repository. Newest entries first.

> **Note on paths:** The spec documents (`docs/SPECIFICATION.md`, `docs/SPEC_LOOP.md`, and
> `docs/spec-loop-runs/`) were removed from the tree. Entries written before that removal still cite
> those `docs/` paths, which no longer exist here. The consolidated
> requirements now live in a PRD outside this repository. Earlier versions of the files are in git history.

> Generated from `progress.yml` by `scripts/gen_docs.py`. Edit `progress.yml`, not this file.

Before opening a PR, run the `pr-readiness` agent (`.claude/agents/pr-readiness.md`) and wait for READY.

## Gateway HTTPS on 127.0.0.2 and container hardening (2026-12-16)

Branch `feat/gateway-tls`:

- `d952695` feat(gateway): opt-in HTTPS for mcp-gateway on 127.0.0.2:443. `docker-compose.tls.yml` layers over the base file; cert and key come from `GATEWAY_TLS_CERT` / `GATEWAY_TLS_KEY`. The alias 127.0.0.2 is used because `ddev-router` holds 127.0.0.1:443.
- `8d6ea74` docs(agents): AGENTS.md is a live progress log, not a historical record.
- `e83ab90` fix(gateway): disable HTTP/3 (`protocols h1 h2`), document the restart after a cert reissue, test the override's ports.
- `ee34b80` chore(compose): `no-new-privileges` on mcp, memfiles, llm-proxy and mcp-gateway; gateway runs as uid 1000.
- `fcdd0f6` chore(mcp): mcp runs as uid 1000; the offline model is baked to `/opt/hf-cache`, world-readable.

The host Docker daemon stays rootful. Elevation is needed only for the daemon to publish 127.0.0.2:443, not inside any container.

Verification: `gen_docs.py --check`: OK. `check_doc_sync.py`: OK. `check_thin_delta.sh`: OK (31 files, 0 violations). `unittest discover`: 41 tests, OK. Live stack: both routes return 200 over HTTPS; the gateway runs as uid 1000 and mcp as uid 1000 (graph_query returns a row); no-new-privileges is set on the four services.

## PR readiness: README rewrite and generated-docs pipeline (2026-12-16)

Two commits on `docs/readme-cleanup` (not yet on `main`):

- `eeae3d6` docs(readme): rewrite README prose and fix the broken config section.
- `c043b45` chore(docs): add the generated-docs pipeline. `scripts/gen_docs.py` renders AGENTS.md and the README generated blocks from this file; `scripts/check_doc_sync.py` checks documented services, env vars and MCP tools; `scripts/check_thin_delta.sh` gates the thin-delta rule; `.github/workflows/lint.yml` runs them in CI; `.claude/agents/pr-readiness.md` is the PR checklist.

Verification from the pr-readiness run on 2026-12-16 (probed before this entry was written, then rerun in full after it): `check_doc_sync.py`: doc-sync: OK. `gen_docs.py --check`: gen_docs: OK. `check_thin_delta.sh`: thin-delta: OK (29 files scanned, 0 violations). `unittest discover`: 36 tests, OK.

## memfiles open-issue fixes (2026-12-02)

- **Issue 2 — FIXED** (commit 759733c). `memfile_create` rolls back the new file and its INDEX.md line on `merged_existing` and returns an error; `synced`/`failed`/`disabled` keep the file. Verified by a separate read-only verifier (PASS). Caveat: `memfiles.tests.test_store` needs `fastmcp` and `packaging` importable on the host; without them the 5 new tests error on import.
- **Issue 7 — TESTED.** With `memfiles` stopped, `POST http://127.0.0.1:8190/n4j-files/mcp` returns **502** (Caddy: `dial tcp: lookup memfiles: i/o timeout`, ~3 s per request). The `/n4j-memory` route is unaffected. After `docker compose start memfiles` the route returned to 200 within about 15 s (a 502 right after healthy is Caddy's cached failure). Behaviour: clients get a clean 502, not a hang or a silent success.
- **Issues 1, 3 — BLOCKED** (no framework update/delete tool; Cypher is barred by G6). **Issue 4** deferred. **Issue 5** needs your approval (DETACH DELETE of `memfiles-sync-probe`). **Issue 8** accepted, unchanged.

- **Issue 6 — FIXED.** `html-artifacts-over-markdown.md` frontmatter `name:` changed to `html-artifacts-over-markdown` (matches filename). Live store lint: 0 errors (was 1). The live store is outside the repo (`MEMORY_FILES_DIR`), so this commit only records the change. Backup of the original in the session scratchpad.

## memfiles sidecar: editing on-disk memories — STAGED, NOT COMMITTED (open issues below)

Five MCP tools edit memory bodies on disk while the graph keeps one pointer per file. The framework has no edit or delete tool, so the tools live in a sidecar (`memfiles`), not a fork: the framework's 16 tools are unchanged.

| Piece | Result |
|-------|--------|
| `memfiles/store.py` | File logic: exact-match edit, index-line sync, archive, lint call. Path guard: theme and slug regexes, no symlinks, no traversal. UTF-8 kept in frontmatter. |
| `memfiles/server.py` | FastMCP server; pointer sync through the framework's `memory_add_entity` over MCP (no Neo4j import). Reports `graph.status` (`synced`, `merged_existing`, `failed`, `disabled`). |
| Tests | `python3 -m unittest memfiles.tests.test_store`: 15 pass. `python3 -m memfiles.tests.e2e_gateway --scratch-store`: 10/10 pass through the gateway, on a scratch copy. |
| Graph sync | Read back with `graph_query`: create wrote the pointer. A same-name write is merged into the existing entity (`long_term.py` returns the existing entity unchanged) and not updated. |
| Live state | `memfiles` mounts the live store via `.env` (`MEMORY_FILES_DIR`, gitignored). Live store lint: unchanged, 1 pre-existing error. |

### Changes staged (`git add .`, 15 files)
- `memfiles/` (new), `docker/memfiles.Dockerfile` (new; copies only `__init__.py`, `store.py`, `server.py`).
- `docker-compose.yml` (`memfiles` service; `/n4j-files` gateway route), `.mcp.json` (`n4j-files`), `README.md`, `.env.example`, `scripts/check_thin_delta.sh` (allow-list: `memfiles/`, `.mcp.json`, `README.md`, the Dockerfile).
- `docs/SPECIFICATION.md`: §3.3 item 6, §7 rows, AC-G7 (§9.2), §10 resolved entry with known limits.

### Open issues (needs fixing)
1. **Graph descriptions are frozen after create.** Description edits and archive markers never reach the graph. Fix needs a framework update tool, or an explicit decision to write Cypher (forbidden by G6). Decision pending.
2. **Create can silently attach to an existing entity.** A same-name entity makes `memory_add_entity` return `merged_existing`, so the new file gets no pointer with its `path` and `theme`, and search cannot reach it. Not yet reproduced with a new file; the probe only covered a same-name re-write. Fix: on `merged_existing` at create, report it as an error and roll back the file, or require a unique pointer name (e.g. `<theme>/<slug>`).
3. **Archived files keep an active-looking pointer** in search. Needs a framework delete or update tool (same root as #1).
4. **No theme edges.** `memory_create_relationship` resolves endpoints by fuzzy name and could link the wrong entity. Deferred until endpoint resolution is exact.
5. **Probe residue in the live graph:** `memfiles-sync-probe` (tooling, not archived). Removing it needs a Cypher `DETACH DELETE`; awaiting approval.
6. **Pre-existing lint error:** `themes/working-style/html-artifacts-over-markdown.md` has `name: html-artifacts-over-markdown-files` (≠ filename). Every response carries it. Fix in the memory store, by hand.
7. **Untested:** behaviour when `memfiles` is down (gateway returns 502 or 404 for `/n4j-files`?); the image has no `depends_on` on purpose, so the gateway starts without it. Test before relying on it.
8. **Unauthenticated write endpoint** on loopback (`/n4j-files`), the same exposure model as `/n4j-memory`. Accepted for now; revisit if the port is ever exposed.
9. **Not committed.** Commit needs your go-ahead.
10. **Spec-loop not run** for this slice (not requested). Run `docs/SPEC_LOOP.md` if you want the four-role verification.

## Operator graph_prune script — BUILT (dry-run verified); G6 amended for this one script

- `scripts/graph_prune.py`: operator-only delete by exact `--name` or `--element-id`. Dry run by default. `--confirm` runs one `DETACH DELETE` in one write transaction. Refuses zero or several matches, and any node whose subtype is not `MEMORY_FILE`, unless `--force-any-subtype` is given. It is not an MCP tool and is not in any Dockerfile or compose file.
- G6 amendment: `scripts/check_thin_delta.sh` allow-lists this script for the Cypher pattern check, and its test file for inventory. The requirements doc is outside this repo, so it still needs the matching change.
- Tests: `python3 -m unittest scripts.tests.test_graph_prune -v` (10 tests, fake driver, no network).
- Dry run against the live graph (via the mcp container, no --confirm): `--name memfiles-sync-probe` matched 1 MEMORY_FILE node with 1 relationship; zero-match name refused with exit 2. Nothing written. The delete itself is not yet run against the live graph.
- Open issues #1 (stale descriptions) and #3 (archived pointers still searchable) are NOT fixed by this. The tool only deletes; it does not update.

## Spec-loop pass: `pin-framework-version` slice — COMPLETE (loop closed, PASS)

Ran one full `docs/SPEC_LOOP.md` pass using the four separated roles (isolated contexts, artifact-only handoffs). Confirmed the framework version pin before merge. Outcome: CONFIRM-NO-CHANGE.

| Stage | Role | Result |
|-------|------|--------|
| 1 | Specification | Gathered PyPI evidence: neo4j-agent-memory==0.2.0 exists (published 2026-05-04, not yanked), all three extras [mcp,sentence-transformers,openai] valid on that release; latest is 0.5.0. Recommended CONFIRM-NO-CHANGE. Assigned SPECIFICATION.md edits to Reconciliation. No Class-1. |
| 2 | Implementation | Reproduced the pip dry-run resolve (exit 0, ~140 deps) + failure path (==99.0.0 → exit 1). docker/mcp.Dockerfile pin already correct; no code change made; SPECIFICATION.md untouched. |
| 3 | Verification | Independently re-ran both pip paths from clean state; confirmed the Dockerfile pin matches (line 13) and git diff empty; model-id floating policy untouched. PASS. One minor finding: handoffs cited line 14, actual is line 13. |
| 4 | Reconciliation | Moved the framework-version half of the §10 item to Resolved (0.2.0 confirmed; upgrade to 0.5.0 deferred to a future slice); kept the Anthropic model-id "floating fact, re-verified per run" policy; corrected the line-13 citation. |

### Requirements outcome
- **PIN-01** — 0.2.0 resolves cleanly (happy path exit 0; failure path ==99.0.0 exit 1, real teeth).
- **PIN-02** — docker/mcp.Dockerfile pin correct and unchanged (CONFIRM-NO-CHANGE).
- **PIN-03** — Anthropic model-id floating-fact policy consistent and untouched.

### Changes landed
- `docs/SPECIFICATION.md` — §10 framework-version item moved to Resolved (confirmed 0.2.0; 0.5.0 upgrade deferred); model-id policy retained. No code changed.
- `docs/spec-loop-runs/pin-framework-version/` — four stage handoffs (+ verification.report.yaml).

## Spec-loop pass: `acg6-lint` slice — COMPLETE (loop closed, PASS)

Ran one full `docs/SPEC_LOOP.md` pass using the four separated roles (isolated contexts, artifact-only handoffs). Mechanised AC-G6's "thin delta" guarantee with an automated lint (chose the stricter automatable rule over merely accepting the file-inventory-plus-review proxy).

| Stage | Role | Result |
|-------|------|--------|
| 1 | Specification | Established the owned delta is tiny (Dockerfile, LiteLLM config, compose, .env.example, one Python file scripts/llm_smoke.py). Recommended LINT (Class-3). Specified check_thin_delta.sh: inventory allow-list + memory-engine-import/Cypher pattern scan, exact-path allow-list for llm_smoke.py. Assigned SPECIFICATION.md edits to Reconciliation. |
| 2 | Implementation | Added scripts/check_thin_delta.sh (pure bash+git+grep, no deps). Self-verified: happy path exit 0; planted violation → exit 1 naming file; removed → exit 0; llm_smoke.py correctly suppressed. SPECIFICATION.md untouched. |
| 3 | Verification | Independently re-ran happy + failure paths; planted a violation even disguised under the allow-listed docs/ prefix (still caught); confirmed llm_smoke.py suppressed by allow-list (not accidental non-match). PASS. Two non-blocking findings: lint only scans tracked files; Check B could over-match comments/strings or miss non-scanned file types. |
| 4 | Reconciliation | Rewrote AC-G6's §9.2 verification method to run bash scripts/check_thin_delta.sh; moved the §10 "only partly mechanisable" item to Resolved with the decision-of-record and the two known limitations. |

### Requirements outcome
- **LINT-01** — clean repo: lint exits 0 (54 files scanned).
- **LINT-02** — planted violation exits non-zero and names the file; removal returns to exit 0.

### Changes landed
- `scripts/check_thin_delta.sh` — new thin-delta lint (Check A inventory + Check B pattern scan; allow-lists scripts/llm_smoke.py).
- `docs/SPECIFICATION.md` — AC-G6 (§9.2) verification method now runs the lint; §10 item moved to Resolved with known limitations.
- `docs/spec-loop-runs/acg6-lint/` — four stage handoffs (+ verification.report.yaml).

## Spec-loop pass: `extractor-wiring-fix` slice — COMPLETE (loop closed, PASS)

Ran one full `docs/SPEC_LOOP.md` pass using the four separated roles (isolated contexts, artifact-only handoffs). Resolved the create_llm_extractor() wiring item (code-hygiene) and re-checked the weak_verification flag against llm-smoke. Outcome: KEEP the env-mirror workaround; important empirical finding about the mock path.

| Stage | Role | Result |
|-------|------|--------|
| 1 | Specification | Recommended KEEP (formally adopt the env-mirror workaround: mcp sets OPENAI_API_KEY/NAM_EXTRACTION__LLM_MODEL mirroring NAM_LLM__*, plus openai pip extra), Class-3, since patching a pinned pip package is brittle and its source isn't in-tree. Defined a falsifiable re-check: claude-mock returns a fixed non-JSON string, so the mock path should yield ZERO MENTIONS-linked entity nodes. |
| 2 | Implementation | No functional code change (clarifying comments already present). Ran the falsifiable check: fresh mock-path memory_store_message → 0 entity nodes, with mcp logs showing "LLMEntityExtractor ... Failed to parse LLM response as JSON". Correctly deferred SPECIFICATION.md edits to Reconciliation. |
| 3 | Verification | Independently reproduced the mock-path check from clean state: 0 entity nodes, same JSON-parse-failure mechanism. PASS on REQ-2. Flagged REQ-1's contradictory_requirement defect (spec handoff wrongly assigned a SPECIFICATION.md edit to Implementation) — same defect class as mcp-env-cleanup; routed to gate 1. |
| 4 | Reconciliation | (after a gate-1 fix reassigning the spec edit) Adopted the KEEP decision-of-record and moved the extractor-wiring item to Resolved; fixed the §10 self-contradiction using the proven fact — llm-smoke's mock-path PASS is correctly scoped to persistence/routing only; genuine structured extraction is proven only by the real GitHub-Models path. |

### Requirements outcome
- **REQ-1** — KEEP the env-mirror extractor wiring, formally adopted and documented (deleting the mirror silently breaks extraction).
- **REQ-2** — proven: mock path yields ZERO structured-extraction entities (JSON-parse failure), so llm-smoke's mock PASS never exercised extraction; resolves the weak_verification flag.

### Process note
- Recurring boundary defect: the specification handoff again bundled a SPECIFICATION.md edit into Implementation scope (contradictory_requirement); caught by the independent verifier, fixed at gate 1, and the edit authored by Reconciliation.

### Changes landed
- `docs/SPECIFICATION.md` — extractor-wiring item moved to Resolved (KEEP decision-of-record); §10 self-contradiction about llm-smoke's extractor exercise fixed with proven evidence. No functional code change.
- `docs/spec-loop-runs/extractor-wiring-fix/` — four stage handoffs (+ verification.report.yaml).

## Spec-loop pass: `github-models-llm-backend` slice — COMPLETE (loop closed, PASS)

Ran one full `docs/SPEC_LOOP.md` pass using the four separated roles (isolated contexts, artifact-only handoffs). Gave the memory framework a WORKING, supported real LLM extraction backend by routing the LiteLLM proxy to GitHub Models (a real OpenAI-compatible API, not a subscription wrapper) — closing the positive real-completion path that prod-anthropic-verify left deferred, without needing an sk-ant-api key.

| Stage | Role | Result |
|-------|------|--------|
| 1 | Specification | Scoped R1–R4 (proxy routes to GitHub Models; real extraction; mcp holds no GitHub key/egress; egress reuses llm-egress-net). Flagged the primary technical risk: the exact LiteLLM model-string/api_base for GitHub Models was unknown. No Class-1 blockers. |
| 2 | Implementation | Retargeted the `claude` model_name to GitHub Models; kept Anthropic under a renamed entry and claude-mock. Resolved the model-string empirically: bare `github/` prefix silently routes to the Azure host, so used `model: openai/gpt-4o-mini` + explicit `api_base: https://models.github.ai/inference`. Live-verified a real 200 completion and real extraction (entities falcon/canyon/dawn). |
| 3 | Verification | Independent judge, re-ran everything from clean state. Overall PASS. Confirmed the real upstream host is models.github.ai (not the Azure fallback), real extraction distinct from stored/mock text, and mcp/neo4j hold no token and cannot reach models.github.ai. .env.example edit judged in-scope; SPECIFICATION.md correctly untouched by Implementation. |
| 4 | Reconciliation | Folded PASS into SPECIFICATION.md §9/§10: positive real-completion path now resolved via GitHub Models; recorded the github/-prefix→Azure constraint and the broad-token security note; downgraded extractor-wiring-fix (extraction now proven end-to-end); narrowed the remaining Anthropic-specific deferral. |

### Requirements verified (final PASS, reproduced from clean state)
- **R1** — the `claude` model routes through llm-proxy to GitHub Models and returns a real 200 completion; proxy logs show a genuine models.github.ai upstream call, no mock string.
- **R2** — a memory_store_message extraction produces genuine GitHub-Models-backed content; bolt read shows real extracted entities, not the mock/verbatim text.
- **R3** — mcp/neo4j hold no GITHUB_API_KEY/GH_TOKEN and cannot resolve/reach models.github.ai, while the real llm-proxy call succeeds.
- **R4** — egress scoped: llm-proxy reaches models.github.ai via the existing llm-egress-net; mcp/neo4j cannot; no new network; no AC-C5 regression.

### Key finding (new constraint)
- LiteLLM's bare `github/` provider prefix silently routes to `models.inference.ai.azure.com`, NOT `models.github.ai`. To hit GitHub Models specifically, use `model: openai/gpt-4o-mini` with explicit `api_base: https://models.github.ai/inference` and `api_key: os.environ/GITHUB_API_KEY`. Recorded as a decision-of-record so it isn't rediscovered.

### Changes landed
- `litellm/config.yaml` — `claude` model_name retargeted to GitHub Models (openai/gpt-4o-mini + explicit api_base); Anthropic entry preserved under a renamed model_name; claude-mock retained.
- `docker-compose.yml` — GITHUB_API_KEY added to the llm-proxy service ONLY (mcp/neo4j unchanged); existing llm-egress-net reused (no new network).
- `.env.example` — documented GITHUB_API_KEY (llm-proxy only).
- `docs/SPECIFICATION.md` — §9/§10 updated: positive real-completion path resolved via GitHub Models; new github/-prefix constraint and scoped-PAT security note recorded; extractor-wiring-fix downgraded; Anthropic-specific path narrowed and de-prioritized.
- `docs/spec-loop-runs/github-models-llm-backend/` — specification, implementation, verification (+ verification.report.yaml), and reconciliation handoffs.

### Security / follow-ups
- This pass used a broad GH_TOKEN. For anything persistent/production, swap to a fine-grained PAT scoped to models:read only, supplied to llm-proxy alone. GitHub Models free tier is rate-limited/prototyping-grade — production scale needs a paid provider key.

### Next slices recommended
- `scope-github-token` — replace the broad GH_TOKEN with a fine-grained models:read PAT for llm-proxy.
- `extractor-wiring-fix` (optional, downgraded) — vendored-package cleanup only; extraction already works end-to-end.
- `prod-anthropic-verify R1` (real Anthropic path) — no longer blocking; only if a real sk-ant-api key appears.

## Spec-loop pass: `prod-anthropic-verify` slice — PARTIAL (R2/R3/R4 verified against real Anthropic; R1 deferred)

Ran one full `docs/SPEC_LOOP.md` pass using the four separated roles (isolated contexts, 
artifact-only handoffs). Goal: provide the positive runtime proof that production 
memory-ingestion traffic is served by the REAL Anthropic model through the LiteLLM proxy 
(the last criterion left unverified after llm-smoke, which used a claude-mock stub). A real 
credential was supplied to llm-proxy only. Routing, isolation, and egress are now verified 
against real Anthropic; the positive completion remains blocked on credential type.

| Stage | Role | Result |
|-------|------|--------|
| 1 | Specification | Scoped R1–R4 against AC-C6/AC-G3. Found a real blocker: both compose networks are `internal: true`, so llm-proxy had no egress to api.anthropic.com. Raised Class-1 decision D1 (how to grant egress); operator chose Option A. |
| 2 | Implementation | Added a new non-internal `llm-egress-net` attached ONLY to llm-proxy (Option A); key sourced into llm-proxy only. Real Anthropic calls reached upstream (genuine request_ids, zero mock strings) but returned account-level errors; also made several out-of-plan changes (model-id bump, --detailed_debug, mcp extractor env, openai pip extra) and flagged two pre-existing extraction bugs. |
| 3 | Verification | Independent judge. Overall FAIL. R2 (real model reached), R3 (mcp key/egress-free), R4 (egress scoped to llm-proxy only, no AC-C5 regression) all PASS, independently reproduced from clean state. R1 NOT verified. Flagged scope creep: revert --detailed_debug; keep model-id (old id 404s) but record as decision; split extractor-wiring fix into its own slice. |
| 4 | Reconciliation | Reverted --detailed_debug; folded R2/R3/R4 PASS + R1 deferral into SPECIFICATION.md §9/§10; recorded model-id decision; split the extractor-wiring fix into a new recommended slice. |

### Requirements outcome
- **R2** — PASS: traffic reaches the real Anthropic API (genuine request_ids, no `mock-ok: llm-smoke local response` string).
- **R3** — PASS: mcp has no ANTHROPIC_API_KEY and cannot resolve/reach api.anthropic.com.
- **R4** — PASS: only llm-proxy gained the non-internal llm-egress-net; mcp/neo4j stay isolated; AC-C5 mutual-unreachability unchanged.
- **R1** — DEFERRED (not verified): no successful real completion produced.

### R1 blocker (root cause)
- The credential supplied is a claude.ai / Claude Code OAuth token, NOT an Anthropic API key. LiteLLM's anthropic/ provider authenticates to api.anthropic.com with an API key (sk-ant-api…) and cannot use an OAuth bearer token, so R1 cannot pass with this credential regardless of correct routing/egress. Closing R1 requires a real sk-ant-api… key supplied only to llm-proxy.

### Changes landed
- `docker-compose.yml` — added non-internal llm-egress-net attached only to llm-proxy (verified R4 egress mechanism); --detailed_debug reverted by Reconciliation.
- `docker/mcp.Dockerfile` — added openai pip extra (load-bearing extractor-wiring fix; split to its own slice for proper verification).
- `litellm/config.yaml` — production Anthropic model id updated from retired claude-3-5-sonnet-latest to a current id (old id 404s on live Anthropic).
- `docs/SPECIFICATION.md` — §9/§10 updated: routing/isolation resolved against real Anthropic; R1 restated as blocked on API-key-vs-OAuth; model-id decision recorded; new extractor-wiring-fix open item (with a weak_verification flag against llm-smoke).
- `docs/spec-loop-runs/prod-anthropic-verify/` — specification, implementation, verification (+ verification.report.yaml), and reconciliation handoffs.

### Next slices recommended
- `extractor-wiring-fix` — now actionable: the framework did not wire NAM_LLM__API_KEY/model into the extractor (pre-existing bug patched via OPENAI_API_KEY/NAM_EXTRACTION__LLM_MODEL/openai extra); needs its own spec-loop pass, and re-checks whether the prior llm-smoke PASS exercised real extractor wiring.
- `prod-anthropic-verify R1 re-run` — blocked pending a genuine sk-ant-api… Anthropic API key supplied only to llm-proxy.

## Spec-loop pass: `mcp-env-cleanup` slice — COMPLETE (loop closed, PASS)

Ran one full `docs/SPEC_LOOP.md` pass using the four separated roles (each isolated
context, artifact-only handoffs) from the `spec-loop` skill. Slice removed dead,
unconsumed MCP transport config (`MCP_TRANSPORT`/`MCP_HOST`/`MCP_PORT`) so the config
surface matches actual runtime behavior. Required one remediation loop after the
independent verifier caught a process/boundary defect.

| Stage | Role | Result |
|-------|------|--------|
| 1 | Specification | Scoped the slice; confirmed all three vars dead (docker-compose.yml env block, .env.example; transport/host/port actually come from hardcoded Dockerfile CMD flags). Amended at gate 1 during remediation to split REQ-2 into REQ-2a/REQ-2b. |
| 2 | Implementation | Removed the three vars from docker-compose.yml (REQ-1) and .env.example (REQ-2a); handoff later corrected so SPECIFICATION.md edits are not an Implementation deliverable. |
| 3 | Verification | Independent judge. First pass FAIL — content PASSED but Implementation had improperly edited docs/SPECIFICATION.md (reserved for Reconciliation). Two further passes narrowed then cleared the defect. Final verdict PASS. |
| 4 | Reconciliation | Adopted/owns the docs/SPECIFICATION.md §7/§10 edits (author of record for REQ-2b); folded the cleanup + defects into the spec; picked next slice. |

### Requirements verified (final PASS)
- **REQ-1** — `MCP_TRANSPORT`/`MCP_HOST`/`MCP_PORT` removed from docker-compose.yml mcp.environment; stack still builds/starts healthy on port 8080 (transport/host/port unchanged, sourced from Dockerfile CMD flags).
- **REQ-2a** — the three vars removed from .env.example (grep: zero live references).
- **REQ-2b** — docs/SPECIFICATION.md §7 dead-var row and §10 open item removed; single permitted §10 resolved-items changelog line remains; edit authored by the Reconciliation stage.

### Process defects found & remediated (value of separated roles)
- **contradictory_requirement** (gate 1) — spec handoff had bundled a gate-6-owned SPECIFICATION.md edit into Implementation's scope; fixed by splitting REQ-2 into REQ-2a (Implementation/.env.example) and REQ-2b (Reconciliation/SPECIFICATION.md).
- **weak_verification** (gate 1) — REQ-2b's grep-only check couldn't detect authorship; added a process/provenance check requiring the SPECIFICATION.md edit be evidenced in reconciliation.handoff.md.
- **handoff_inconsistency** (gate 2 artifact) — implementation.handoff.md still claimed the SPECIFICATION.md edit; corrected so its owned changes are only docker-compose.yml + .env.example, making the handoffs mutually consistent.

### Changes landed
- `docker-compose.yml` — removed `MCP_TRANSPORT`/`MCP_HOST`/`MCP_PORT` from the mcp service environment.
- `.env.example` — removed the MCP transport section and the three vars.
- `docs/SPECIFICATION.md` — removed the §7 table row and §10 open item; added a §10 resolved-items entry (authored by Reconciliation).
- `docs/spec-loop-runs/mcp-env-cleanup/` — specification, implementation, verification (+ verification.report.yaml), and reconciliation handoffs.

### Next slice recommended
`prod-anthropic-verify` — the only remaining unverified criterion (real Anthropic positive path), still blocked pending a real `ANTHROPIC_API_KEY` supplied only to llm-proxy. Non-blocked fallback: pin the exact neo4j-agent-memory framework and Anthropic model versions (§10, no credential needed).

## Spec-loop pass: `llm-smoke` slice — COMPLETE (loop closed)

Ran one full `docs/SPEC_LOOP.md` pass using the four separated roles (each in an
isolated context, artifact-only handoffs) from the `spec-loop` skill.

| Stage | Role | Result |
|-------|------|--------|
| 1 | Specification | Pre-existing. Re-scoped the slice to a LiteLLM `claude-mock` mock backend, removing the real-Anthropic-key blocker for local smoke. |
| 2 | Implementation | 5 files changed; requirements R1–R4 implemented with runtime evidence. |
| 3 | Verification | **PASS** — R1–R4 independently reproduced from a clean state. Found one specification defect (`weak_verification` on R2). No implementation defects. |
| 4 | Reconciliation | Folded PASS results + the R2 defect into `docs/SPECIFICATION.md`; loop closed. |

### Requirements verified (runtime, reproduced from clean state)
- **R1** — LLM routing/isolation is proxy-only: `claude-mock` returns 200 via LiteLLM; `mcp` has no `ANTHROPIC_API_KEY`; egress to Anthropic blocked; no fallback on wrong key.
- **R2** — LLM-triggering `memory_store_message` persists a queryable node in local Neo4j (verified via direct bolt read).
- **R3** — Runtime offline embedder: `HF_HUB_OFFLINE=1`/`TRANSFORMERS_OFFLINE=1`, baked `BAAI/bge-small-en-v1.5` loads from cache, 384-dim vectors, indexes ONLINE.
- **R4** — Semantic vector search returns a token-disjoint paraphrase hit (similarity 0.826).

### Changes landed
- `litellm/config.yaml` — added `claude-mock` model with `mock_response`.
- `docker-compose.yml` — added `HF_HUB_OFFLINE`/`TRANSFORMERS_OFFLINE` to `mcp`.
- `.env.example` — documented `claude-mock` local-smoke default + offline flags.
- `scripts/llm_smoke.py` — new smoke driver (store → bolt read → paraphrase search).
- `docs/SPECIFICATION.md` — §9 slice-status (AC-C6/AC-G3/AC-G2/AC-G5 runtime-verified via mock; real-Anthropic path deferred), §9.2 AC-G2 verification method tightened to force the failure branch, §10 open/resolved items updated.
- `docs/spec-loop-runs/llm-smoke/` — implementation, verification, and reconciliation handoffs + `verification.report.yaml`.

### Next slice recommended
`prod-anthropic-verify` — the only remaining unverified criterion (real Anthropic positive path), pending a credentialed key supplied only to `llm-proxy`.
