import asyncio
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from memfiles.store import INDEX_LINE_MAX, MemoryStoreError, Store

INDEX = "# Tooling\n\n- [alpha](alpha.md) — the alpha memory\n- [beta](beta.md) — the beta memory\n"


def _doc(slug: str, desc: str = "alpha desc", body: str = "Body one.\nBody two.\n") -> str:
    return (f'---\nname: {slug}\ndescription: "{desc}"\nmetadata:\n  node_type: memory\n'
            f"  type: project\n  modified: 2000-01-01T00:00:00.000Z\n---\n{body}")


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        root = self.tmp / "store"
        (root / "themes" / "tooling").mkdir(parents=True)
        (root / "themes" / "tooling" / "INDEX.md").write_text(INDEX, encoding="utf-8")
        (root / "themes" / "tooling" / "alpha.md").write_text(_doc("alpha"), encoding="utf-8")
        (root / "themes" / "tooling" / "beta.md").write_text(_doc("beta", "beta desc"), encoding="utf-8")
        (root / "tools").mkdir()
        shutil.copy(Path(__file__).with_name("lint_stub.py"), root / "tools" / "lint_memory.py")
        self.root = root
        self.store = Store(root)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def read(self, rel):
        return (self.root / rel).read_text(encoding="utf-8")

    # reads
    def test_list_and_read(self):
        rows = self.store.list_memories("tooling")
        self.assertEqual({r["slug"] for r in rows}, {"alpha", "beta"})
        alpha = next(r for r in rows if r["slug"] == "alpha")
        self.assertEqual(alpha["description"], "alpha desc")
        self.assertEqual(alpha["type"], "project")
        got = self.store.read_memory("tooling", "alpha")
        self.assertEqual(got["status"], "ok")
        self.assertIn("Body one.", got["body"])

    # validation
    def test_rejects_traversal_and_bad_names(self):
        for theme, slug in [("../x", "alpha"), ("tooling", "../../etc/passwd"),
                            ("*", "alpha"), ("tooling", "Alpha"), ("nope", "alpha")]:
            with self.assertRaises(MemoryStoreError, msg=(theme, slug)):
                self.store.read_memory(theme, slug)

    def test_refuses_symlinked_memory(self):
        target = self.tmp / "outside.md"
        target.write_text(_doc("evil"), encoding="utf-8")
        link = self.root / "themes" / "tooling" / "linked.md"
        os.symlink(target, link)
        with self.assertRaises(MemoryStoreError):
            self.store.edit_memory("tooling", "linked", "Body", "X")

    # create
    def test_create_writes_file_and_index_line(self):
        out = self.store.create_memory("tooling", "gamma", "gamma desc", "reference", "Big body.\n", title="gamma")
        self.assertTrue((self.root / "themes/tooling/gamma.md").exists())
        self.assertIn("(gamma.md)", self.read("themes/tooling/INDEX.md"))
        self.assertEqual(out["index_line"], "- [gamma](gamma.md) — gamma desc")
        self.assertIn("name: gamma", self.read("themes/tooling/gamma.md"))

    def test_create_refuses_existing_and_duplicate_index(self):
        with self.assertRaises(MemoryStoreError):
            self.store.create_memory("tooling", "alpha", "d", "project", "x")
        index = self.root / "themes/tooling/INDEX.md"
        index.write_text(INDEX + "- [g](gamma.md) — dup\n", encoding="utf-8")
        with self.assertRaises(MemoryStoreError):
            self.store.create_memory("tooling", "gamma", "d", "project", "x")

    def test_create_keeps_utf8_in_frontmatter(self):
        self.store.create_memory("tooling", "gamma", "gamma — with em dash", "reference", "x\n")
        text = self.read("themes/tooling/gamma.md")
        self.assertIn('description: "gamma — with em dash"', text)
        self.assertNotIn("\\" + "u2014", text)

    def test_create_enforces_index_line_limit_and_type(self):
        with self.assertRaises(MemoryStoreError):
            self.store.create_memory("tooling", "gamma", "x" * INDEX_LINE_MAX, "project", "x")
        with self.assertRaises(MemoryStoreError):
            self.store.create_memory("tooling", "gamma", "ok", "bogus", "x")
        self.assertFalse((self.root / "themes/tooling/gamma.md").exists())

    # edit
    def test_edit_exact_unique_match_only(self):
        self.store.edit_memory("tooling", "alpha", "Body one.", "Body ONE.")
        self.assertIn("Body ONE.", self.read("themes/tooling/alpha.md"))
        with self.assertRaises(MemoryStoreError):
            self.store.edit_memory("tooling", "alpha", "Body", "X")  # "Body" occurs twice
        self.assertIn("Body two.", self.read("themes/tooling/alpha.md"))

    def test_edit_ambiguous_refused_unless_replace_all(self):
        (self.root / "themes/tooling/alpha.md").write_text(_doc("alpha", body="zz zz zz\n"), encoding="utf-8")
        with self.assertRaises(MemoryStoreError):
            self.store.edit_memory("tooling", "alpha", "zz", "yy")
        out = self.store.edit_memory("tooling", "alpha", "zz", "yy", replace_all=True)
        self.assertEqual(out["replacements"], 3)
        self.assertIn("yy yy yy", self.read("themes/tooling/alpha.md"))

    def test_edit_cannot_change_name_or_break_frontmatter(self):
        with self.assertRaises(MemoryStoreError):
            self.store.edit_memory("tooling", "alpha", "name: alpha", "name: other")
        with self.assertRaises(MemoryStoreError):
            self.store.edit_memory("tooling", "alpha", "---\n", "")
        self.assertIn("name: alpha", self.read("themes/tooling/alpha.md"))

    def test_edit_description_updates_index_line_keeps_title(self):
        out = self.store.edit_memory("tooling", "alpha", "alpha desc", "new desc")
        self.assertTrue(out["description_changed"])
        self.assertTrue(out["index_updated"])
        self.assertIn("- [alpha](alpha.md) — new desc", self.read("themes/tooling/INDEX.md"))

    def test_edit_bumps_modified_stamp(self):
        self.store.edit_memory("tooling", "alpha", "Body one.", "Body 1.")
        self.assertNotIn("2000-01-01", self.read("themes/tooling/alpha.md"))

    def test_edit_body_leaves_index_alone(self):
        before = self.read("themes/tooling/INDEX.md")
        out = self.store.edit_memory("tooling", "alpha", "Body one.", "Body 1.")
        self.assertFalse(out["description_changed"])
        self.assertEqual(before, self.read("themes/tooling/INDEX.md"))

    # archive
    def test_archive_moves_file_and_drops_index_line(self):
        out = self.store.archive_memory("tooling", "beta")
        self.assertFalse((self.root / "themes/tooling/beta.md").exists())
        self.assertTrue((self.root / out["archived_to"]).exists())
        self.assertNotIn("(beta.md)", self.read("themes/tooling/INDEX.md"))
        got = self.store.read_memory("tooling", "beta")
        self.assertEqual(got["status"], "archived")

    # lint
    def test_lint_reports_errors_for_file(self):
        res = self.store.lint("themes/tooling/alpha.md")
        self.assertEqual(res["exit"], 1)
        self.assertEqual(res["total_errors"], 1)
        self.assertEqual(len(res["errors_for_this_file"]), 1)


if __name__ == "__main__":
    unittest.main()


# Index with CRLF endings and no trailing newline: the cases where a text-mode rewrite changes bytes.
INDEX_CRLF_NO_EOL = (
    b"# Tooling\r\n\r\n- [alpha](alpha.md) \xe2\x80\x94 the alpha memory\r\n"
    b"- [beta](beta.md) \xe2\x80\x94 the beta memory"
)


def _server_module(memory_root: str):
    """memfiles.server builds its STORE at import time, so point MEMORY_ROOT at a scratch store first."""
    with mock.patch.dict(os.environ, {"MEMORY_ROOT": memory_root}):
        from memfiles import server
    return server


class CreateRollbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        root = self.tmp / "store"
        (root / "themes" / "tooling").mkdir(parents=True)
        self.index = root / "themes" / "tooling" / "INDEX.md"
        self.index.write_bytes(INDEX_CRLF_NO_EOL)
        self.file = root / "themes" / "tooling" / "gamma.md"
        (root / "tools").mkdir()
        shutil.copy(Path(__file__).with_name("lint_stub.py"), root / "tools" / "lint_memory.py")
        self.store = Store(root)
        self.server = _server_module(str(root))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _create(self, sync_result: dict) -> dict:
        tool = getattr(self.server.memfile_create, "fn", self.server.memfile_create)
        sync = mock.AsyncMock(return_value=sync_result)
        with mock.patch.object(self.server, "STORE", self.store), \
                mock.patch.object(self.server, "_sync_pointer", sync):
            return asyncio.run(tool(theme="tooling", slug="gamma", description="gamma desc",
                                    memory_type="reference", body="Body.\n"))

    def test_merged_existing_rolls_back_file_and_index(self):
        before = self.index.read_bytes()
        result = self._create({"status": "merged_existing", "matched": "gamma"})
        self.assertIn("error", result)
        self.assertIn("gamma", result["error"])
        self.assertIn("different slug", result["error"])
        self.assertFalse(self.file.exists())
        self.assertEqual(self.index.read_bytes(), before)
        json.dumps(result)

    def test_synced_keeps_file_and_index_line(self):
        result = self._create({"status": "synced", "result": {}})
        self.assertNotIn("error", result)
        self.assertEqual(result["graph"]["status"], "synced")
        self.assertTrue(self.file.exists())
        self.assertIn(b"(gamma.md)", self.index.read_bytes())
        self.assertNotIn("undo", result)
        json.dumps(result)

    def test_failed_and_disabled_keep_file(self):
        for status in ("failed", "disabled"):
            with self.subTest(status=status):
                result = self._create({"status": status, "error": "x"})
                self.assertNotIn("error", result)
                self.assertTrue(self.file.exists())
                self.file.unlink()
                self.index.write_bytes(INDEX_CRLF_NO_EOL)

    def test_undo_refuses_when_file_changed_since_create(self):
        created = self.store.create_memory("tooling", "gamma", "gamma desc", "reference", "x\n")
        self.file.write_text("edited by someone else\n", encoding="utf-8")
        with self.assertRaises(MemoryStoreError):
            self.store.undo_create("tooling", "gamma", created["undo"])
        self.assertTrue(self.file.exists())

    def test_undo_refuses_when_index_changed_since_create(self):
        created = self.store.create_memory("tooling", "gamma", "gamma desc", "reference", "x\n")
        self.index.write_bytes(self.index.read_bytes() + b"- [other](other.md) \xe2\x80\x94 x\n")
        with self.assertRaises(MemoryStoreError):
            self.store.undo_create("tooling", "gamma", created["undo"])
        self.assertTrue(self.file.exists())
