import importlib.util
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("check_doc_sync", SCRIPTS / "check_doc_sync.py")
cds = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cds)

COMPOSE = """\
services:
  neo4j:
    image: neo4j:5
    environment:
      NEO4J_AUTH: neo4j/${NEO4J_PASSWORD:-change-me}
    ports:
      - "127.0.0.1:7474:7474"
"""

BASE = {
    "docker-compose.yml": COMPOSE,
    ".env.example": "NEO4J_PASSWORD=change-me\n",
    "README.md": """\
# Demo

One service, orchestrated by `docker-compose.yml`:

| Service | Role |
|---|---|
| `neo4j` | Graph store. |

Set `NEO4J_PASSWORD` in `.env`. Tools: `memfile_list`.
""",
    "memfiles/server.py": "@mcp.tool\nasync def memfile_list(theme=None):\n    return {}\n",
}


class DocSyncTests(unittest.TestCase):
    def run_on(self, overrides=None, known=(), external=()):
        files = {**BASE, **(overrides or {})}
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for rel, text in files.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return cds.run_checks(root, known=set(known), external=set(external))

    def test_clean_fixture_has_no_findings(self):
        self.assertEqual(self.run_on(), [])

    def test_undocumented_service(self):
        findings = self.run_on({"docker-compose.yml": COMPOSE + "  extra:\n    image: x\n"})
        self.assertTrue(any("extra" in f and "architecture table" in f for f in findings), findings)

    def test_service_count_mismatch(self):
        readme = BASE["README.md"].replace("One service", "Two services")
        findings = self.run_on({"README.md": readme})
        self.assertTrue(any("'Two services'" in f for f in findings), findings)

    def test_all_interfaces_port_is_flagged(self):
        compose = COMPOSE.replace('"127.0.0.1:7474:7474"', '"7474:7474"')
        findings = self.run_on({"docker-compose.yml": compose})
        self.assertTrue(any("all interfaces" in f for f in findings), findings)

    def test_known_exposure_must_be_in_readme(self):
        compose = COMPOSE.replace('"127.0.0.1:7474:7474"', '"7474:7474"')
        findings = self.run_on({"docker-compose.yml": compose}, known={("neo4j", "7474")})
        self.assertTrue(any("does not mention it" in f for f in findings), findings)

    def test_known_exposure_mentioned_in_readme_passes(self):
        compose = COMPOSE.replace('"127.0.0.1:7474:7474"', '"7474:7474"')
        readme = BASE["README.md"] + "\nPort 7474 is published on all interfaces.\n"
        findings = self.run_on({"docker-compose.yml": compose, "README.md": readme}, known={("neo4j", "7474")})
        self.assertEqual(findings, [])

    def test_stale_known_exposure_is_flagged(self):
        findings = self.run_on(known={("neo4j", "7474")})
        self.assertTrue(any("no longer publishes" in f and "7474" in f for f in findings), findings)

    def test_undefined_compose_variable(self):
        compose = COMPOSE + "    command: ${MISSING_VAR}\n"
        findings = self.run_on({"docker-compose.yml": compose})
        self.assertTrue(any("MISSING_VAR" in f for f in findings), findings)

    def test_dead_env_variable(self):
        findings = self.run_on({".env.example": "NEO4J_PASSWORD=change-me\nUNUSED_THING=1\n"})
        self.assertTrue(any("UNUSED_THING" in f for f in findings), findings)

    def test_broken_markdown_link(self):
        readme = BASE["README.md"] + "\nSee [guide](./docs/guide.md).\n"
        findings = self.run_on({"README.md": readme})
        self.assertTrue(any("docs/guide.md" in f for f in findings), findings)

    def test_external_path_is_allowed(self):
        readme = BASE["README.md"] + "\nRuns `tools/lint_memory.py`.\n"
        self.assertEqual(self.run_on({"README.md": readme}, external={"tools/lint_memory.py"}), [])

    def test_tool_drift_both_ways(self):
        server = BASE["memfiles/server.py"] + "\n@mcp.tool\nasync def memfile_new(): return {}\n"
        readme = BASE["README.md"] + "\nAlso `memfile_gone`.\n"
        findings = self.run_on({"memfiles/server.py": server, "README.md": readme})
        self.assertTrue(any("memfile_new" in f and "does not mention" in f for f in findings), findings)
        self.assertTrue(any("memfile_gone" in f and "does not define" in f for f in findings), findings)

    def test_repo_is_in_sync(self):
        self.assertEqual(cds.run_checks(REPO), [])


    def _copy_sources(self):
        import shutil
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for rel in ["docker-compose.yml", ".env.example", "memfiles/server.py", "progress.yml", "AGENTS.md", "README.md"]:
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO / rel, root / rel)
        return root

    def test_generated_docs_current_in_repo(self):
        self.assertEqual(cds.generated_findings(REPO), [])

    def test_drift_between_readme_and_sources_is_reported(self):
        root = self._copy_sources()
        compose_path = root / "docker-compose.yml"
        compose_path.write_text(compose_path.read_text(encoding="utf-8").replace("Local bolt-backed", "Changed role"), encoding="utf-8")
        findings = cds.generated_findings(root)
        self.assertTrue(any("drift: README.md is stale" in f for f in findings), findings)

    def test_missing_documentation_is_reported(self):
        root = self._copy_sources()
        compose = (root / "docker-compose.yml").read_text(encoding="utf-8").replace("x-doc:", "x-note:")
        (root / "docker-compose.yml").write_text(compose, encoding="utf-8")
        findings = cds.generated_findings(root)
        self.assertTrue(any(f.startswith("missing documentation") and "x-doc.role" in f for f in findings), findings)


if __name__ == "__main__":
    unittest.main()
