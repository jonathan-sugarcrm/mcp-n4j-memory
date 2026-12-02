import os
import shutil
import tempfile
import unittest
from pathlib import Path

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
