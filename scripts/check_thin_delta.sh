#!/usr/bin/env bash
# check_thin_delta.sh — AC-G6 thin-delta lint.
#
# Mechanically enforces the "thin delta" guarantee (G6; the requirements doc lives outside this repo):
# this repo owns only a small, framework-free delta (compose/config/docs/one smoke
# script) and must never accumulate bespoke memory-engine (Neo4j) driver code or
# hand-written Cypher for memory operations outside two known, legitimate
# exceptions: the verification bolt read in scripts/llm_smoke.py, and the
# operator-only delete in scripts/graph_prune.py (not an MCP tool).
#
# Two checks, both scanning `git ls-files` (tracked/staged files only):
#   A. Inventory  — every tracked file must match the owned-delta allow-list.
#   B. Pattern    — every tracked *.py/*.ts/*.js/*.go file must not contain a
#                   memory-engine import or a memory-op Cypher clause opener,
#                   except the exact allow-listed paths in pattern_exceptions.
#
# Exit 0 when clean, 1 on any violation. Prints one line per violation:
#   <check>: <path>[:<line>] <reason>
#
# Pure bash + git + grep. No new dependencies.

set -u

violations=0

# --- Check A: file inventory allow-list -------------------------------------

# Allow-listed directory prefixes (any file under these paths is permitted).
allow_dir_prefixes=(
  ".agents/"
  ".claude/"
  ".github/"
  ".vscode/"
  "docs/"
  "memfiles/"
)

# Allow-listed exact file paths.
allow_exact_files=(
  ".env.example"
  ".gitignore"
  ".mcp.json"
  "AGENTS.md"
  "README.md"
  "docker-compose.yml"
  "docker-compose.tls.yml"
  "docker/mcp.Dockerfile"
  "docker/memfiles.Dockerfile"
  "litellm/config.yaml"
  "progress.yml"
  "scripts/llm_smoke.py"
  "scripts/check_thin_delta.sh"
  "scripts/graph_prune.py"
  "scripts/tests/test_graph_prune.py"
  "scripts/check_doc_sync.py"
  "scripts/tests/test_check_doc_sync.py"
  "scripts/tests/test_gateway_tls.py"
  "scripts/gen_docs.py"
  "scripts/tests/test_gen_docs.py"
)

is_allowed_path() {
  local path="$1"
  for prefix in "${allow_dir_prefixes[@]}"; do
    case "$path" in
      "$prefix"*) return 0 ;;
    esac
  done
  for exact in "${allow_exact_files[@]}"; do
    if [ "$path" = "$exact" ]; then
      return 0
    fi
  done
  return 1
}

file_count=0
while IFS= read -r path; do
  [ -z "$path" ] && continue
  file_count=$((file_count + 1))
  if ! is_allowed_path "$path"; then
    echo "inventory: ${path} unexpected file outside the owned-delta allow-list"
    violations=$((violations + 1))
  fi
done < <(git ls-files)

# --- Check B: memory-engine import / Cypher-clause pattern lint -------------

pattern_exceptions=(
  "scripts/llm_smoke.py"    # verification bolt read (llm-smoke)
  "scripts/graph_prune.py"  # operator-only delete, not an MCP tool (G6 exception)
)

# Patterns that indicate bespoke memory-engine driver usage or hand-written
# Cypher for memory operations.
pattern_regex='^[[:space:]]*(import neo4j|from neo4j)|GraphDatabase|MATCH \(|MERGE \(|CREATE \('

while IFS= read -r path; do
  [ -z "$path" ] && continue
  case "$path" in
    *.py|*.ts|*.js|*.go) ;;
    *) continue ;;
  esac
  excepted=0
  for exc in "${pattern_exceptions[@]}"; do
    if [ "$path" = "$exc" ]; then excepted=1; fi
  done
  if [ "$excepted" -eq 1 ]; then
    continue
  fi
  if [ ! -f "$path" ]; then
    continue
  fi
  while IFS=: read -r lineno line; do
    [ -z "$lineno" ] && continue
    echo "pattern: ${path}:${lineno} matches memory-engine import or Cypher clause opener (${line# })"
    violations=$((violations + 1))
  done < <(grep -nE "$pattern_regex" "$path")
done < <(git ls-files)

# --- Summary -----------------------------------------------------------------

if [ "$violations" -eq 0 ]; then
  echo "thin-delta: OK (${file_count} files scanned, 0 violations)"
  exit 0
else
  echo "thin-delta: FAIL (${file_count} files scanned, ${violations} violation(s))"
  exit 1
fi
