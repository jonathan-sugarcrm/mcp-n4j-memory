"""memfiles: MCP tools that edit on-disk memory files.

Sidecar to the neo4j-agent-memory server. Memory bodies stay on disk under MEMORY_ROOT;
this service is the only container with that directory mounted. After each write it keeps
one pointer entity per file in the graph, using the framework's own MCP endpoint (it never
talks to Neo4j directly).
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import os

from fastmcp import Client, FastMCP

from memfiles.store import MemoryStoreError, Store, _nested_field, _top_field

MEMORY_ROOT = os.environ.get("MEMORY_ROOT", "/memory")
GRAPH_URL = os.environ.get("MEMFILES_GRAPH_URL", "http://mcp:8080/mcp")
GRAPH_SYNC = os.environ.get("MEMFILES_GRAPH_SYNC", "1") != "0"

STORE = Store(MEMORY_ROOT)  # fails at startup if the memory store is not mounted

mcp = FastMCP(
    name="memfiles",
    instructions=(
        "Edit memory files that live on disk. Use memfile_list to find a memory, memfile_read to "
        "read its full body, and memfile_edit for exact-text replacements (old_text must match "
        "exactly once unless replace_all). memfile_create adds a new memory to a theme. "
        "memfile_archive moves a memory out of the way without deleting it. Results include a "
        "lint check and the graph-sync status."
    ),
)


def _rel(slug: str, theme: str) -> str:
    return f"themes/{theme}/{slug}.md"


def _graph_result_text(result) -> str:
    content = getattr(result, "content", None)
    if content:
        return getattr(content[0], "text", str(content[0]))
    return str(result)


async def _sync_pointer(slug: str, theme: str, description: str, memory_type: str,
                        rel: str, archived: bool = False) -> dict:
    """Upsert the graph pointer for one file. Failure is reported, not raised: the file write stands."""
    if not GRAPH_SYNC:
        return {"status": "disabled"}
    prefix = f"[archived {dt.date.today().isoformat()}] " if archived else ""
    args = {
        "name": slug,
        "entity_type": "OBJECT",
        "subtype": "MEMORY_FILE",
        "description": f"{prefix}[{theme}] {description}",
        "metadata": {"path": rel, "theme": theme, "memory_type": memory_type},
    }
    try:
        async with Client(GRAPH_URL) as client:
            result = await client.call_tool("memory_add_entity", args)
        text = _graph_result_text(result)
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = {}
        if isinstance(parsed, dict) and parsed.get("error"):
            return {"status": "failed", "error": parsed["error"]}
        dedup = (parsed or {}).get("deduplication", {}) if isinstance(parsed, dict) else {}
        if dedup.get("action") == "merged":
            # The framework returns the existing same-name entity unchanged, and its MCP tools
            # cannot update one. The description and metadata here are NOT written to the graph.
            return {"status": "merged_existing", "matched": dedup.get("matched_entity_name"),
                    "note": "graph entity already existed; its description was not updated by this write"}
        return {"status": "synced", "result": parsed or text}
    except Exception as e:  # graph unreachable must not undo the file write
        return {"status": "failed", "error": f"{type(e).__name__}: {e}"}


def _error(e: Exception) -> dict:
    return {"error": str(e)}


@mcp.tool
async def memfile_list(theme: str | None = None) -> dict:
    """List memory files with their frontmatter summary and size. Bodies are not included.

    Args:
        theme: Optional theme folder name (e.g. 'tooling'). Omit to list every theme.
    """
    try:
        return {"memories": await asyncio.to_thread(STORE.list_memories, theme)}
    except MemoryStoreError as e:
        return _error(e)


@mcp.tool
async def memfile_read(theme: str, slug: str) -> dict:
    """Read one memory file: its frontmatter and full body.

    Args:
        theme: Theme folder name, e.g. 'tooling'.
        slug: File name without .md (also the frontmatter name).
    """
    try:
        return await asyncio.to_thread(STORE.read_memory, theme, slug)
    except MemoryStoreError as e:
        return _error(e)


@mcp.tool
async def memfile_create(theme: str, slug: str, description: str, memory_type: str,
                         body: str, title: str | None = None) -> dict:
    """Create a memory file in an existing theme and add its line to the theme INDEX.md.

    If the graph already has an entity with this name, the file and its index line are rolled
    back and an error is returned: pick a different slug.

    Args:
        theme: Existing theme folder name. New themes are created by hand.
        slug: New file name without .md: lowercase letters, digits, '-' and '_'.
        description: One line, under about 100 characters, shown in the index and the graph.
        memory_type: One of user, feedback, project, reference.
        body: Markdown body. It can be large; it is written to disk, not to the graph.
        title: Optional index link text (defaults to slug).
    """
    try:
        created = await asyncio.to_thread(
            STORE.create_memory, theme, slug, description, memory_type, body, title)
    except MemoryStoreError as e:
        return _error(e)
    undo = created.pop("undo")  # internal: only used for the rollback below
    rel = _rel(slug, theme)
    graph = await _sync_pointer(slug, theme, description, memory_type, rel)
    if graph.get("status") == "merged_existing":
        # The graph kept the existing same-name entity, so this file would get no pointer of its own
        # and search could not reach it. Undo the create and refuse.
        name = graph.get("matched") or slug
        try:
            await asyncio.to_thread(STORE.undo_create, theme, slug, undo)
        except Exception as e:  # report, do not raise: the caller must learn which files are left
            return {"error": (f"graph entity '{name}' already exists, and rolling back {rel} failed ({e}). "
                              f"Check {rel} and themes/{theme}/INDEX.md by hand, then pick a different slug.")}
        return {"error": (f"graph entity '{name}' already exists, so memory {theme}/{slug} was not created. "
                          "Pick a different slug.")}
    lint = await asyncio.to_thread(STORE.lint, rel)
    return {**created, "graph": graph, "lint": lint}


@mcp.tool
async def memfile_edit(theme: str, slug: str, old_text: str, new_text: str,
                       replace_all: bool = False) -> dict:
    """Edit a memory file by exact text replacement.

    old_text must appear exactly once unless replace_all is true. Changing the description
    line also updates the theme INDEX.md line. name: cannot change. The graph pointer keeps
    the description it was created with (see graph.status 'merged_existing').

    Args:
        theme: Theme folder name.
        slug: File name without .md.
        old_text: Exact text to replace (include enough context to be unique).
        new_text: Replacement text.
        replace_all: Replace every occurrence instead of requiring exactly one.
    """
    try:
        edited = await asyncio.to_thread(
            STORE.edit_memory, theme, slug, old_text, new_text, replace_all)
    except MemoryStoreError as e:
        return _error(e)
    rel = _rel(slug, theme)
    result = {**edited}
    if edited["description_changed"]:
        fm = await asyncio.to_thread(STORE.read_memory, theme, slug)
        mtype = _nested_field(fm["frontmatter"], "type") or "reference"
        result["graph"] = await _sync_pointer(slug, theme, edited["description"], mtype, rel)
    result["lint"] = await asyncio.to_thread(STORE.lint, rel)
    return result


@mcp.tool
async def memfile_archive(theme: str, slug: str) -> dict:
    """Move a memory file to archive/<date>/<theme>/ and remove its index line. Never deletes.

    The graph pointer is not removed and is not re-marked as archived (graph.status
    'merged_existing'): the framework has no delete or update tool. memfile_read reports
    the archived location.

    Args:
        theme: Theme folder name.
        slug: File name without .md.
    """
    try:
        before = await asyncio.to_thread(STORE.read_memory, theme, slug)
        archived = await asyncio.to_thread(STORE.archive_memory, theme, slug)
    except MemoryStoreError as e:
        return _error(e)
    rel = _rel(slug, theme)
    fm = before["frontmatter"]
    graph = await _sync_pointer(
        slug, theme, _top_field(fm, "description") or slug,
        _nested_field(fm, "type") or "reference", rel, archived=True)
    lint = await asyncio.to_thread(STORE.lint, rel)
    return {**archived, "graph": graph, "lint": lint}


if __name__ == "__main__":
    mcp.run(transport="http", host="0.0.0.0", port=int(os.environ.get("MEMFILES_PORT", "8080")))
