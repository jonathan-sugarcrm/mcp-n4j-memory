import contextlib
import importlib.util
import io
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("gen_docs", SCRIPTS / "gen_docs.py")
gd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gd)

COMPOSE = """\
networks:
  db-net:
    internal: true
  mcp-ingress-net: {}
services:
  neo4j:
    image: neo4j:5
    environment:
      NEO4J_AUTH: neo4j/${NEO4J_PASSWORD:-change-me}
    ports:
      - "7474:7474"
    networks:
      - db-net
    x-doc:
      role: Graph database.
  gateway:
    image: caddy
    ports:
      - "127.0.0.1:${N4J_MCP_PORT:-8190}:8080"
    networks:
      - db-net
      - mcp-ingress-net
    x-doc:
      role: Ingress | entry point.
"""

ENV = """\
# --- Neo4j (consumed by: neo4j) ---
# doc: Database password.
NEO4J_PASSWORD=change-me
# --- Gateway ---
# doc: Host port.
N4J_MCP_PORT=8190
"""

SERVER = '''\
@mcp.tool
async def memfile_list(theme=None):
    """List memory files.

    Args:
        theme: optional.
    """
    return {}


async def helper():
    """Not a tool."""
'''

README = """\
# Demo

<!-- gen:services -->
<!-- /gen:services -->

<!-- gen:env -->
<!-- /gen:env -->

<!-- gen:tools -->
<!-- /gen:tools -->
"""

PROGRESS = """\
preamble: |2
  # Log

  Intro.
entries:
  - heading: "First (2026-01-01)"
    body: |2
      Body line.
"""

FILES = {
    "docker-compose.yml": COMPOSE,
    ".env.example": ENV,
    "memfiles/server.py": SERVER,
    "README.md": README,
    "progress.yml": PROGRESS,
}


class GenDocsTests(unittest.TestCase):
    def make_root(self, overrides=None):
        files = {**FILES, **(overrides or {})}
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for rel, text in files.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return root

    def test_agents_rendered_from_entries(self):
        out = gd.render_all(self.make_root())["AGENTS.md"]
        self.assertEqual(out, "# Log\n\nIntro.\n\n## First (2026-01-01)\n\nBody line.\n")

    def test_services_table(self):
        readme = gd.render_all(self.make_root())["README.md"]
        self.assertIn("Two services, orchestrated by `docker-compose.yml`:", readme)
        self.assertIn("| `neo4j` | Graph database. | db-net (internal) | 7474 (all interfaces) |", readme)
        self.assertIn("| `gateway` | Ingress \\| entry point. | db-net (internal), mcp-ingress-net | 127.0.0.1:8190 |", readme)

    def test_env_groups_and_consumers(self):
        readme = gd.render_all(self.make_root())["README.md"]
        self.assertIn("### Neo4j", readme)
        self.assertIn("| `NEO4J_PASSWORD` | neo4j | Database password. |", readme)
        self.assertIn("### Gateway", readme)
        self.assertIn("| `N4J_MCP_PORT` | gateway | Host port. |", readme)

    def test_env_variable_without_doc_fails(self):
        with self.assertRaises(gd.GenError):
            gd.render_all(self.make_root({".env.example": "NEO4J_PASSWORD=change-me\n"}))

    def test_service_without_role_fails(self):
        compose = COMPOSE.replace("      role: Graph database.\n", "")
        with self.assertRaises(gd.GenError):
            gd.render_all(self.make_root({"docker-compose.yml": compose}))

    def test_tools_from_docstrings_only_mcp_tools(self):
        readme = gd.render_all(self.make_root())["README.md"]
        self.assertIn("| `memfile_list` | List memory files. |", readme)
        self.assertNotIn("helper", readme)

    def test_tool_without_docstring_fails(self):
        server = "@mcp.tool\nasync def memfile_list():\n    return {}\n"
        with self.assertRaises(gd.GenError):
            gd.render_all(self.make_root({"memfiles/server.py": server}))

    def test_missing_readme_markers_fail(self):
        with self.assertRaises(gd.GenError):
            gd.render_all(self.make_root({"README.md": "# Demo\n"}))

    def test_check_detects_stale_then_passes_after_write(self):
        root = self.make_root()
        # main() prints its status lines; keep them out of the test output.
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(gd.main(["gen_docs.py", "--check", str(root)]), 1)
            self.assertEqual(gd.main(["gen_docs.py", str(root)]), 0)
            self.assertEqual(gd.main(["gen_docs.py", "--check", str(root)]), 0)

    def test_repo_generated_files_are_current(self):
        outputs = gd.render_all(REPO)
        for rel, text in outputs.items():
            self.assertEqual((REPO / rel).read_text(encoding="utf-8"), text, f"{rel} is stale")


if __name__ == "__main__":
    unittest.main()
