#!/usr/bin/env python3
"""check_doc_sync.py: flag drift between the repo's config and the docs that describe it.

Checks, each reported as one line "<check>: <detail>":
  services  README architecture table and the "N services" count match docker-compose.yml.
  ports     every host port published on a non-loopback address is in KNOWN_EXPOSED and is
            mentioned in README.md. Every KNOWN_EXPOSED entry is still published.
  env       every ${VAR} used in docker-compose.yml is defined in .env.example, and every
            .env.example variable is used by a non-Markdown file in the repo.
  paths     every repo path cited in README.md (a Markdown link, or a backticked path that
            contains "/") exists, except EXTERNAL_PATHS.
  tools     memfile_* tools named in README.md match the @mcp.tool functions in
            memfiles/server.py, in both directions.

Usage: python3 scripts/check_doc_sync.py [repo_root]
Exit 0 when in sync, 1 on any finding. Needs PyYAML. Reads .env.example, never .env.
"""
import os
import re
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit("check_doc_sync: PyYAML is required (pip install pyyaml)")

# (compose service, host port) pairs published on all interfaces that README.md tracks as
# known issues. Remove an entry once its mapping is fixed.
KNOWN_EXPOSED = {
    ("neo4j", "7474"),
    ("neo4j", "7687"),
    ("llm-proxy", "4000"),
}

# Paths README.md cites that live outside this repository.
EXTERNAL_PATHS = {"tools/lint_memory.py"}

SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".venv", "memory-files"}
PATH_SUFFIXES = (".py", ".sh", ".yml", ".yaml", ".md", ".json", ".example", ".Dockerfile", ".toml")
NUMBER_WORDS = {w: i for i, w in enumerate(
    "one two three four five six seven eight nine ten".split(), start=1)}
LOOPBACK = {"127.0.0.1", "localhost"}

LINK_RE = re.compile(r"\]\(([^)\s]+)\)")
TICK_RE = re.compile(r"`([^`\s]+)`")
DEFAULT_RE = re.compile(r"\$\{[A-Za-z0-9_]+:-([^}]*)\}")
VAR_REF_RE = re.compile(r"\$\{([A-Z][A-Z0-9_]*)")
ENV_LINE_RE = re.compile(r"^#?\s*([A-Z][A-Z0-9_]*)=", re.M)
TABLE_SERVICE_RE = re.compile(r"^\|\s*`([a-z0-9-]+)`\s*\|", re.M)
COUNT_RE = re.compile(r"\b([A-Za-z]+) services?, orchestrated by")
TOOL_DEF_RE = re.compile(r"@mcp\.tool\s*\n\s*(?:async\s+)?def (\w+)")
TOOL_NAME_RE = re.compile(r"\bmemfile_\w+\b")


def _read(root, rel):
    return (root / rel).read_text(encoding="utf-8", errors="replace")


def _repo_files(root):
    """(relative path, text) for every repo file except .env (secrets) and Markdown."""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            if name == ".env" or (name.startswith(".env.") and name != ".env.example"):
                continue
            path = Path(dirpath) / name
            rel = path.relative_to(root).as_posix()
            if rel.endswith(".md") or rel in {".env.example", "progress.yml"}:
                continue
            yield rel, path.read_text(encoding="utf-8", errors="replace")


def check_services(compose, readme):
    findings = []
    services = set(compose.get("services") or {})
    listed = set(TABLE_SERVICE_RE.findall(readme))
    for name in sorted(services - listed):
        findings.append(f"services: {name} is in docker-compose.yml but not in the README architecture table")
    for name in sorted(listed - services):
        findings.append(f"services: README architecture table lists {name}, which is not in docker-compose.yml")
    match = COUNT_RE.search(readme)
    if match and NUMBER_WORDS.get(match.group(1).lower()) != len(services):
        findings.append(f"services: README says '{match.group(1)} services', docker-compose.yml defines {len(services)}")
    return findings


def _published(compose):
    """Yield (service, ip, host_port) for every host port mapping in docker-compose.yml."""
    for service, cfg in (compose.get("services") or {}).items():
        for mapping in (cfg or {}).get("ports") or []:
            parts = DEFAULT_RE.sub(r"\1", str(mapping)).split(":")
            if len(parts) == 3:
                ip, host = parts[0], parts[1]
            elif len(parts) == 2:
                ip, host = "", parts[0]
            else:
                continue
            if host:
                yield service, ip, host


def check_ports(compose, readme, known=KNOWN_EXPOSED):
    findings = []
    exposed = set()
    for service, ip, host in _published(compose):
        if ip in LOOPBACK:
            continue
        key = (service, host)
        exposed.add(key)
        if key not in known:
            findings.append(
                f"ports: {service} publishes host port {host} on all interfaces and it is not a known issue "
                "(bind it to 127.0.0.1, or add it to KNOWN_EXPOSED with a README note)")
        elif not re.search(rf"(?<!\d){re.escape(host)}(?!\d)", readme):
            findings.append(f"ports: {service} port {host} is exposed but README.md does not mention it")
    for service, host in sorted(known - exposed):
        findings.append(f"ports: KNOWN_EXPOSED lists {service} {host}, but docker-compose.yml no longer publishes it; remove the entry")
    return findings


def check_env(root, compose_text, example_text):
    findings = []
    example_vars = set(ENV_LINE_RE.findall(example_text))
    for name in sorted(set(VAR_REF_RE.findall(compose_text)) - example_vars):
        findings.append(f"env: docker-compose.yml uses ${{{name}}} but .env.example does not define it")
    code_text = "\n".join(text for _, text in _repo_files(root))
    for name in sorted(example_vars):
        if not re.search(rf"\b{name}\b", code_text):
            findings.append(f"env: .env.example defines {name}, but no non-Markdown file in the repo uses it")
    return findings


def check_paths(root, readme, external=EXTERNAL_PATHS):
    findings = []
    top_level = {p.name for p in root.iterdir()}
    targets = set()
    for target in LINK_RE.findall(readme):
        if "://" in target or target.startswith(("#", "mailto:")):
            continue
        targets.add(target.split("#")[0])
    for token in TICK_RE.findall(readme):
        if "/" in token and not any(c in token for c in "<>*${}:") and (
                token.endswith(PATH_SUFFIXES) or token.split("/")[0] in top_level):
            targets.add(token)
    for target in sorted(targets):
        rel = target[2:] if target.startswith("./") else target
        rel = rel.rstrip("/")
        if not rel or rel in external:
            continue
        if not (root / rel).exists():
            findings.append(f"paths: README.md cites {target}, which does not exist")
    return findings


def check_tools(root, readme):
    server_path = root / "memfiles" / "server.py"
    if not server_path.exists():
        return ["tools: memfiles/server.py not found"]
    defined = set(TOOL_DEF_RE.findall(server_path.read_text(encoding="utf-8")))
    named = set(TOOL_NAME_RE.findall(readme))
    findings = [f"tools: README.md names {n}, which memfiles/server.py does not define" for n in sorted(named - defined)]
    findings += [f"tools: memfiles/server.py defines {n}, which README.md does not mention" for n in sorted(defined - named)]
    return findings


def run_checks(root, known=KNOWN_EXPOSED, external=EXTERNAL_PATHS):
    root = Path(root)
    compose_text = _read(root, "docker-compose.yml")
    compose = yaml.safe_load(compose_text) or {}
    readme = _read(root, "README.md")
    example = _read(root, ".env.example")
    findings = []
    findings += check_services(compose, readme)
    findings += check_ports(compose, readme, known)
    findings += check_env(root, compose_text, example)
    findings += check_paths(root, readme, external)
    findings += check_tools(root, readme)
    return findings


def generated_findings(root):
    """Missing documentation in annotated sources, and drift between generated docs and their sources."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import gen_docs
    try:
        outputs = gen_docs.render_all(root)
    except gen_docs.GenError as err:
        return [f"missing documentation: {err}"]
    except OSError as err:
        return [f"missing documentation: cannot read a generator source ({err.filename})"]
    return [f"drift: {rel} is stale (its sources changed); run scripts/gen_docs.py"
            for rel, text in outputs.items() if not (root / rel).exists() or (root / rel).read_text(encoding="utf-8") != text]


def main(argv):
    root = Path(argv[1]) if len(argv) > 1 else Path(__file__).resolve().parent.parent
    findings = run_checks(root) + generated_findings(root)
    for finding in findings:
        print(finding)
    if findings:
        print(f"doc-sync: FAIL ({len(findings)} finding(s))")
        return 1
    print("doc-sync: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
