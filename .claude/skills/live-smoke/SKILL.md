---
name: live-smoke
description: Run the read-only live Garmin smoke check with Dani's locally configured key and record the result in the roadmap.
disable-model-invocation: true
---

# Live smoke check

Run this only when Dani asks. It uses the real Garmin account.

1. Confirm that a key is configured without reading or printing it: `.env` in the repository root, or `garmin-api-key` in the directory named by `GARMIN_CONFIG_DIR`.
2. Run `uv run --locked --env-file .env garmin-performance-mcp --smoke`. Omit `--env-file .env` when the key comes from `GARMIN_CONFIG_DIR` or the environment. The command exchanges the key and requests at most one running activity from the last 28 dates. It prints only a status line.
3. To check a tool end to end, call it through the MCP client and report only aggregated or status information. Do not paste activity data into files, commits or docs.
4. Add a dated line to `docs/roadmap.md` naming the client, its version and the protocol path tested (for example, Claude Code over stdio, or the Python SDK stdio client).

Error codes: `missing_key`, `key_rejected` and `rate_limit` are explained in the README troubleshooting section.
