"""On-disk memory store for memfiles.

Memory bodies live as markdown files under MEMORY_ROOT in the shared-memory layout:
themes/<theme>/<slug>.md (frontmatter + body), one INDEX.md per theme, and archive/ for
retired files. Nothing here talks to Neo4j; the graph is updated by server.py.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

MEMORY_TYPES = ("user", "feedback", "project", "reference")
INDEX_LINE_MAX = 150  # shared-memory README: index lines stay under 150 characters
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_FM_RE = re.compile(r"\A---\n(.*?)\n---\n", re.S)
_INDEX_TITLE_RE = re.compile(r"^- \[(.*?)\]\(")


class MemoryStoreError(Exception):
    """A request the store refuses. The message is safe to return to the caller."""


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def split_frontmatter(text: str) -> tuple[str, str]:
    m = _FM_RE.match(text)
    if not m:
        raise MemoryStoreError("file has no frontmatter block")
    return m.group(1), text[m.end():]


def _top_field(fm: str, key: str) -> str | None:
    m = re.search(rf"^{key}:[ \t]*(.*)$", fm, re.M)
    return _unquote(m.group(1)) if m else None


def _nested_field(fm: str, key: str) -> str | None:
    m = re.search(rf"^\s+{key}:[ \t]*(.*)$", fm, re.M)
    return _unquote(m.group(1)) if m else None


def _unquote(v: str) -> str:
    v = v.strip()
    if v.startswith('"'):
        try:
            return json.loads(v)
        except ValueError:
            return v.strip('"')
    return v.strip("'")


def _check_description(description: str) -> None:
    if not description or not description.strip():
        raise MemoryStoreError("description must not be empty")
    if "\n" in description or "\r" in description:
        raise MemoryStoreError("description must be a single line")


def _index_line(title: str, slug: str, description: str) -> str:
    line = f"- [{title}]({slug}.md) — {description}"
    if len(line) > INDEX_LINE_MAX:
        raise MemoryStoreError(
            f"index line is {len(line)} chars; the limit is {INDEX_LINE_MAX}. Shorten the description."
        )
    return line


def _find_index_lines(index_text: str, slug: str) -> list[int]:
    needle = f"({slug}.md)"
    return [i for i, line in enumerate(index_text.split("\n")) if needle in line]


def _set_modified(text: str) -> str:
    m = _FM_RE.match(text)
    if not m:
        return text
    fm, stamp = m.group(1), _now()
    if re.search(r"^\s+modified:", fm, re.M):
        fm = re.sub(r"^(\s+)modified:.*$", lambda mm: f"{mm.group(1)}modified: {stamp}", fm, count=1, flags=re.M)
    elif re.search(r"^metadata:\s*$", fm, re.M):
        fm = re.sub(r"^metadata:\s*$", lambda mm: f"metadata:\n  modified: {stamp}", fm, count=1, flags=re.M)
    return "---\n" + fm + "\n---\n" + text[m.end():]


def _atomic_write(path: Path, text: str | bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        if isinstance(text, bytes):
            with os.fdopen(fd, "wb") as f:
                f.write(text)
        else:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _write_new(path: Path, text: str) -> None:
    with open(path, "x", encoding="utf-8", newline="\n") as f:  # fails if the file exists
        f.write(text)


class Store:
    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        if not (self.root / "themes").is_dir():
            raise MemoryStoreError(f"{self.root} has no themes/ directory; is the memory store mounted?")

    # --- path handling -------------------------------------------------------

    def _rel(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    @staticmethod
    def _check_theme(theme: str) -> None:
        if not theme or not _SLUG_RE.match(theme):
            raise MemoryStoreError(f"invalid theme name: {theme!r}")

    @staticmethod
    def _check_slug(slug: str) -> None:
        if not slug or not _SLUG_RE.match(slug):
            raise MemoryStoreError(f"invalid slug: {slug!r} (lowercase letters, digits, '-' and '_')")

    def _theme_dir(self, theme: str) -> Path:
        self._check_theme(theme)
        d = self.root / "themes" / theme
        if d.is_symlink() or not d.is_dir():
            raise MemoryStoreError(
                f"unknown theme: {theme!r}. New themes are created by hand and listed in MEMORY.md."
            )
        return d

    def _memory_path(self, theme: str, slug: str) -> Path:
        self._check_slug(slug)
        p = self._theme_dir(theme) / f"{slug}.md"
        if p.is_symlink():
            raise MemoryStoreError(f"refusing to follow a symlink: {self._rel(p)}")
        if not p.resolve().is_relative_to(self.root):
            raise MemoryStoreError("path escapes the memory root")
        return p

    def _index(self, theme: str) -> Path:
        index = self._theme_dir(theme) / "INDEX.md"
        if not index.is_file():
            raise MemoryStoreError(f"{theme}/INDEX.md is missing")
        return index

    # --- reads ---------------------------------------------------------------

    def _summary(self, theme: str, p: Path) -> dict:
        text = p.read_text(encoding="utf-8", errors="replace")
        try:
            fm, _ = split_frontmatter(text)
        except MemoryStoreError:
            fm = ""
        return {
            "theme": theme,
            "slug": p.stem,
            "name": _top_field(fm, "name"),
            "description": _top_field(fm, "description"),
            "type": _nested_field(fm, "type"),
            "modified": _nested_field(fm, "modified"),
            "bytes": p.stat().st_size,
            "path": self._rel(p),
        }

    def list_memories(self, theme: str | None = None) -> list[dict]:
        if theme:
            themes = [theme]
        else:
            themes = sorted(
                d.name for d in (self.root / "themes").iterdir() if d.is_dir() and not d.is_symlink()
            )
        out: list[dict] = []
        for t in themes:
            d = self._theme_dir(t)
            for p in sorted(d.glob("*.md")):
                if p.name == "INDEX.md" or p.is_symlink():
                    continue
                out.append(self._summary(t, p))
        return out

    def _find_archived(self, theme: str, slug: str) -> Path | None:
        hits = sorted((self.root / "archive").glob(f"*/{theme}/{slug}.md"))
        return hits[-1] if hits else None

    def read_memory(self, theme: str, slug: str) -> dict:
        self._check_theme(theme)
        self._check_slug(slug)
        p = self._memory_path(theme, slug) if (self.root / "themes" / theme).is_dir() else None
        if p is None or not p.exists():
            arch = self._find_archived(theme, slug)
            if arch:
                return {"status": "archived", "path": self._rel(arch),
                        "note": "This memory was archived. Read the file at this path if you need it."}
            raise MemoryStoreError(f"no memory {theme}/{slug}")
        text = p.read_text(encoding="utf-8")
        fm, body = split_frontmatter(text)
        return {"status": "ok", "path": self._rel(p), "bytes": p.stat().st_size,
                "frontmatter": fm, "body": body}

    # --- writes --------------------------------------------------------------

    def create_memory(self, theme: str, slug: str, description: str, memory_type: str,
                      body: str, title: str | None = None) -> dict:
        p = self._memory_path(theme, slug)
        if p.exists():
            raise MemoryStoreError(f"{theme}/{slug}.md already exists; use memfile_edit")
        _check_description(description)
        if memory_type not in MEMORY_TYPES:
            raise MemoryStoreError(f"type must be one of {', '.join(MEMORY_TYPES)}")
        index = self._index(theme)
        line = _index_line(title or slug, slug, description)
        index_before = index.read_bytes()  # exact bytes, so a rollback can restore them unchanged
        index_text = index.read_text(encoding="utf-8")
        if _find_index_lines(index_text, slug):
            raise MemoryStoreError(f"{theme}/INDEX.md already lists {slug}.md")
        fm = (
            "---\n"
            f"name: {slug}\n"
            f"description: {json.dumps(description, ensure_ascii=False)}\n"
            "metadata:\n"
            "  node_type: memory\n"
            f"  type: {memory_type}\n"
            f"  modified: {_now()}\n"
            "---\n"
        )
        file_text = fm + body.rstrip("\n") + "\n"
        _write_new(p, file_text)
        try:
            if index_text and not index_text.endswith("\n"):
                index_text += "\n"
            index_after = (index_text + line + "\n").encode("utf-8")
            _atomic_write(index, index_after)
        except BaseException:
            p.unlink(missing_ok=True)  # keep the store consistent: no file without an index line
            raise
        undo = {"file_bytes": file_text.encode("utf-8"), "index_before": index_before,
                "index_after": index_after}
        return {"path": self._rel(p), "index_line": line, "undo": undo}

    def undo_create(self, theme: str, slug: str, undo: dict) -> dict:
        """Reverse one create_memory call: remove its file and restore INDEX.md byte for byte.

        Refuses, and changes nothing, if the file or INDEX.md no longer matches what the create wrote.
        """
        p = self._memory_path(theme, slug)
        index = self._index(theme)
        if not p.is_file() or p.read_bytes() != undo["file_bytes"]:
            raise MemoryStoreError(f"{self._rel(p)} changed or is missing since create; not removing it")
        if index.read_bytes() != undo["index_after"]:
            raise MemoryStoreError(f"{self._rel(index)} changed since create; not restoring it")
        _atomic_write(index, undo["index_before"])  # index first: a failure here leaves the file and index as create wrote them
        p.unlink()
        return {"removed": self._rel(p)}

    def edit_memory(self, theme: str, slug: str, old_text: str, new_text: str,
                    replace_all: bool = False) -> dict:
        p = self._memory_path(theme, slug)
        if not p.exists():
            raise MemoryStoreError(f"no memory {theme}/{slug}")
        if not old_text:
            raise MemoryStoreError("old_text must not be empty")
        text = p.read_text(encoding="utf-8")
        count = text.count(old_text)
        if count == 0:
            raise MemoryStoreError("old_text not found; nothing changed")
        if count > 1 and not replace_all:
            raise MemoryStoreError(f"old_text matches {count} times; make it unique or set replace_all")
        new = text.replace(old_text, new_text) if replace_all else text.replace(old_text, new_text, 1)

        fm_old, _ = split_frontmatter(text)
        fm_new, _ = split_frontmatter(new)  # refuses edits that break the frontmatter
        if _top_field(fm_new, "name") != slug:
            raise MemoryStoreError("edit must not change name:; it must equal the slug")
        old_desc, new_desc = _top_field(fm_old, "description"), _top_field(fm_new, "description")
        desc_changed = old_desc != new_desc
        index_changed = False
        index_text = None
        if desc_changed:
            _check_description(new_desc or "")
            index = self._index(theme)
            index_text = index.read_text(encoding="utf-8")
            hits = _find_index_lines(index_text, slug)
            if len(hits) != 1:
                raise MemoryStoreError(f"{theme}/INDEX.md must list {slug}.md exactly once (found {len(hits)})")
            lines = index_text.split("\n")
            m = _INDEX_TITLE_RE.match(lines[hits[0]])
            title = m.group(1) if m else slug
            lines[hits[0]] = _index_line(title, slug, new_desc or "")
            index_text = "\n".join(lines)
            index_changed = True

        _atomic_write(p, _set_modified(new))
        if index_changed:
            _atomic_write(self._index(theme), index_text)
        return {"path": self._rel(p), "replacements": count if replace_all else 1,
                "description_changed": desc_changed, "index_updated": index_changed,
                "description": new_desc}

    def archive_memory(self, theme: str, slug: str) -> dict:
        """Move the file to archive/<date>/<theme>/. Never deletes."""
        p = self._memory_path(theme, slug)
        if not p.exists():
            raise MemoryStoreError(f"no memory {theme}/{slug}")
        dest_dir = self.root / "archive" / dt.date.today().isoformat() / theme
        dest = dest_dir / f"{slug}.md"
        if dest.exists():
            raise MemoryStoreError(f"{self._rel(dest)} already exists; resolve by hand")
        index = self._index(theme)
        index_text = index.read_text(encoding="utf-8")
        lines = index_text.split("\n")
        hits = _find_index_lines(index_text, slug)
        kept = [l for i, l in enumerate(lines) if i not in hits]
        dest_dir.mkdir(parents=True, exist_ok=True)
        os.replace(p, dest)
        if hits:
            _atomic_write(index, "\n".join(kept))
        return {"archived_to": self._rel(dest), "index_line_removed": bool(hits)}

    # --- checks --------------------------------------------------------------

    def lint(self, rel_path: str | None = None) -> dict:
        script = self.root / "tools" / "lint_memory.py"
        if not script.is_file():
            return {"status": "unavailable", "note": "tools/lint_memory.py not found"}
        proc = subprocess.run([sys.executable, str(script), str(self.root)],
                              capture_output=True, text=True, timeout=120)
        errors: list[str] = []
        in_errors = False
        for line in proc.stdout.splitlines():
            if line.startswith("ERRORS ("):
                in_errors = True
            elif line.startswith("WARNINGS ("):
                in_errors = False
            elif in_errors and line.startswith("  "):
                errors.append(line.strip())
        result = {"exit": proc.returncode, "total_errors": len(errors),
                  "errors_for_this_file": [e for e in errors if rel_path and rel_path in e]}
        if proc.returncode not in (0, 1):
            result["stderr"] = proc.stderr[-500:]
        return result
