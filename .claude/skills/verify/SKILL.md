---
name: verify
description: Run the project's lint, format, type and test checks before committing a change to Garmin Performance MCP.
---

# Verify

Run from the repository root and report each result.

```sh
uv run --locked ruff check
uv run --locked ruff format --check
uv run --locked mypy
uv run --locked pytest
```

If a check fails, fix the cause rather than loosening the rule. Use `uv run --locked ruff format` only on files you changed. After a dependency change, run `uv lock` and `uv sync --locked` first.

Then check the "Validation by change type" and "What to update" tables in `CLAUDE.md` for the extra checks and documents this change needs.
