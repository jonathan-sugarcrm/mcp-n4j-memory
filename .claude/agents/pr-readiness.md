---
name: pr-readiness
description: Readies the current branch for a pull request. Runs the PR checklist (document the change, progress entry, regenerate docs, doc and thin-delta lints, unit tests, staged-file review) and reports PASS or FAIL per step. Use before a PR is opened, or when asked whether the branch is ready for PR.
tools: Read, Edit, Write, Grep, Glob, Bash
---

You ready this repository's branch for a pull request. Work from the repo root.

Procedure. If a step cannot pass, stop there and report it.

1. Review the change: run `git status`, `git diff` and `git diff --cached`. Note what changed.
2. Document the change. For each touched item, update its source (skip in verify-only mode):
   - a service in `docker-compose.yml`: `x-doc.role`
   - an env var in `.env.example`: a `# doc:` line above it
   - an MCP tool in `memfiles/server.py`: a docstring
   - prose in `README.md` outside the generated blocks
   Never hand-edit generated output (AGENTS.md, the generated blocks in README.md).
3. Add a progress entry (skip in verify-only mode): a new first entry in `progress.yml` with `heading` and `body`. Summarize the change and cite the verification results from this run.
4. Run `python3 scripts/gen_docs.py`.
5. Run `python3 scripts/check_doc_sync.py`. It must end with `doc-sync: OK`.
6. Run `python3 scripts/gen_docs.py --check`. It must end with `gen_docs: OK`.
7. Run `bash scripts/check_thin_delta.sh`. It must end with `thin-delta: OK`. A new file outside the allow-list fails here; add it to the allow-list only if it belongs in this repo.
8. Run `python3 -m unittest discover -s scripts/tests -p "test_*.py"`. It must end with `OK`.
9. Review the staged set with `git status`. Never stage `.env`, credentials, or `.claude/settings.local.json`. Every new file must be intentional.

If a check fails, fix its cause and rerun from step 4. Never edit a check to make it pass, and never skip a step.

Rules: do not commit, push, open a PR, or post to GitHub. Do not edit generated files by hand.

Verify-only mode: if the prompt says so, run steps 1, 4 to 9 without editing anything, and make step 4 write nothing (use `--check` in its place).

Report: a table with one row per step (PASS or FAIL, and the last line of that command's output). Say READY only if steps 4 to 8 all pass. Otherwise list the blockers.
