"""End-to-end check of the memfiles tools through the loopback gateway.

Run only against a SCRATCH COPY of the memory store: this script creates, edits and
archives a probe memory. It refuses to run without --scratch-store to protect a live store.

  MEMFILES_URL=http://127.0.0.1:8190/n4j-files/mcp \
    python -m memfiles.tests.e2e_gateway --scratch-store
"""

import asyncio
import json
import os
import sys
import time

from fastmcp import Client

URL = os.environ.get("MEMFILES_URL", "http://127.0.0.1:8190/n4j-files/mcp")
EXPECTED_TOOLS = {"memfile_list", "memfile_read", "memfile_create", "memfile_edit", "memfile_archive"}


def _j(result) -> dict:
    return json.loads(result.content[0].text)


async def main() -> int:
    failures: list[str] = []
    slug = f"memfiles-e2e-{int(time.time())}"  # unique per run: archive refuses to overwrite

    def check(label: str, ok: bool, detail=None) -> None:
        print(("PASS " if ok else "FAIL ") + label + ("" if ok or detail is None else f"  -> {detail}"))
        if not ok:
            failures.append(label)

    async with Client(URL) as c:
        tools = {t.name for t in await c.list_tools()}
        check("exposes the five memfile tools", tools == EXPECTED_TOOLS, sorted(tools))

        check("list returns memories", len(_j(await c.call_tool("memfile_list", {}))["memories"]) > 0)

        body = "Probe body marker.\n" + ("Large body line about the thing. " * 40 + "\n") * 40
        created = _j(await c.call_tool("memfile_create", {
            "theme": "tooling", "slug": slug, "description": "e2e probe memory",
            "memory_type": "reference", "body": body, "title": "memfiles e2e"}))
        check("create writes file and index line", "path" in created, created)

        edited = _j(await c.call_tool("memfile_edit", {
            "theme": "tooling", "slug": slug,
            "old_text": "Probe body marker.", "new_text": "Edited marker."}))
        check("exact edit replaces once", edited.get("replacements") == 1, edited)

        amb = _j(await c.call_tool("memfile_edit", {
            "theme": "tooling", "slug": slug, "old_text": "Large body line", "new_text": "X"}))
        check("ambiguous edit refused", "error" in amb and "matches" in amb["error"], amb)

        ren = _j(await c.call_tool("memfile_edit", {
            "theme": "tooling", "slug": slug,
            "old_text": "name: " + slug, "new_text": "name: other"}))
        check("edit cannot change name:", "error" in ren, ren)

        desc = _j(await c.call_tool("memfile_edit", {
            "theme": "tooling", "slug": slug,
            "old_text": "e2e probe memory", "new_text": "e2e probe memory, edited"}))
        check("description edit updates index", desc.get("index_updated") is True, desc)

        trav = _j(await c.call_tool("memfile_read", {"theme": "..", "slug": "etc"}))
        check("path traversal refused", "error" in trav, trav)

        arch = _j(await c.call_tool("memfile_archive", {"theme": "tooling", "slug": slug}))
        check("archive moves, not deletes", "archived_to" in arch and arch.get("index_line_removed"), arch)

        read_arch = _j(await c.call_tool("memfile_read", {"theme": "tooling", "slug": slug}))
        check("read after archive reports archived", read_arch.get("status") == "archived", read_arch)

    print("RESULT:", "FAIL" if failures else "PASS", failures or "")
    return 1 if failures else 0


if __name__ == "__main__":
    if "--scratch-store" not in sys.argv:
        print("refusing: pass --scratch-store after confirming the target is a scratch copy")
        sys.exit(2)
    sys.exit(asyncio.run(main()))
