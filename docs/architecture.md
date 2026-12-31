# Architecture

The MCP process uses the official Python SDK's `MCPServer` over standard input and output. SDK v2 renamed the supported FastMCP API to `MCPServer`. [SDK migration notes](https://py.sdk.modelcontextprotocol.io/whats-new/)

1. `config.py` validates the process credential and optional athlete YAML. `save_athlete_context` merges confirmed sections into the profile. `body_log.py` reads and writes the athlete-entered body measurement log. `workout_fit.py` validates structured workouts and writes them as FIT workout files, and `exercises.py` searches the strength exercise catalogue in Garmin's FIT profile. All three write through a synced temporary file; workout files are published with a hard link that fails if the name exists, the others with an atomic replace.
2. `garmin.py` owns the HTTP session, key exchange, bearer renewal and GET allowlist.
3. `data.py` handles paging and response shape. `models.py` projects documented fields into metric units.
4. `analytics.py` computes descriptive statistics on typed data. `service.py` controls history coverage and combines recovery sources.
5. `fit_splits.py` decodes an activity's original file on demand with Garmin's FIT SDK and computes splits from timestamps, distance, pulse, altitude, power and running dynamics. ZIP and FIT sizes are bounded, and decoding runs off the stdio event loop.
6. `server.py` exposes typed tools, named prompts and Markdown resources. `coaching.py` contains the guidance shipped with the Python package.

The client uses a fixed HTTPS host, follows no redirects and ignores process proxy settings. The only POST is the official key exchange. After a successful exchange, an in-memory token cache uses the JWT expiry to renew 30 seconds early. A GET rejected with 401 can trigger one renewal and one retry. The process treats the JWT as an opaque bearer credential. Decoding the expiry schedules renewal and grants no local authority. Concurrent requests share the renewal lock.

Transient failures permit at most three attempts. Each attempt has connection and read timeouts, a 20-second deadline and a response size bound. The server honors Garmin's `Retry-After` on 429 before making another request in the same process, and returns a rate-limit error if that wait exceeds five seconds. The local cooldown is capped at five minutes, so an oversized header cannot block the server until restart. The API does not publish a numerical request quota. Logs and tool errors omit HTTP response bodies, headers and rejected input values.

Activities are fetched on demand. A list call returns a page and a raw-record offset. Historical analysis reads at most 20 pages of 50 records, deduplicates by activity ID and marks incomplete or invalid data. Because Garmin uses offset pagination, activities added or edited during a scan can affect results. Garmin's local activity dates govern querying and aggregation. Activity `local_start` is always the naive local wall-clock time, and `timezone` names its IANA zone when Garmin supplies it or when the athlete's zone is used to derive the local time from UTC. `utc_start` keeps the source UTC timestamp. Recovery uses Garmin's wellness calendar dates.

The local process has no activity or wellness cache and ships no HTTP server. It writes only the athlete profile, the athlete-entered body log `body-measurements.json` next to it and FIT workout files in a `workouts` folder there, and never replaces an existing workout file. A workout response gives the file name and the folder relative to the home directory, not an absolute path. FIT downloads and decoded records stay in memory while the tool calculates the splits. The response omits the archive, original records and coordinates. Clients receive compact projections, including health measurements and activity timestamps. Any transmission beyond the local MCP process is controlled by the connected client. Garmin documentation, tests with synthetic HTTP, local MCP negotiation and authenticated live checks are separate verification steps.

## Installation paths

Every path runs the same `garmin-performance-mcp` entry point over local `stdio` with `uv` and the pinned lock.

- **Installed copy.** The Claude Code plugin (`.claude-plugin/`) and the generic client configuration both start the server from a Git clone with `uv run --project <clone> --locked --no-dev`. They set `GARMIN_CONFIG_DIR=~/.garmin-performance-mcp`, so the key and athlete profile live outside the code and survive updates. The plugin manifest has no `version`, so Claude Code uses the commit and every push to `main` reaches users who update.
- **Checkout.** The project `.mcp.json` and `.claude/launch.json` (MCP Inspector) run from the repository with `--env-file .env`. The key comes from the environment and the profile is the ignored `athlete.yaml` in the working directory.

The plugin skill in `skills/garmin-training/` guides setup for installed copies. Project skills, rules and subagents for development live in `.claude/`.

## Future remote transport

A remote adapter can reuse normalization, calculations and tool schemas over Streamable HTTP. Resolve the Garmin client, token cache and athlete profile from the authenticated account for each request. The current process-wide credential and local profile directory belong to the desktop entry point. Remote deployment would require HTTPS, MCP authorization, per-account isolation and verification of Garmin's terms for the intended use. [MCP authorization](https://py.sdk.modelcontextprotocol.io/run/authorization/) · [Garmin access tiers](https://developer.garmin.com/gc-developer-program/overview/)

Check setup and tool calls separately in ChatGPT, Claude and other target clients, including the mobile apps and account tiers the deployment is meant to support. Each client controls who may add a custom connector and where its tools are available. [ChatGPT custom MCP servers](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt) · [Claude remote connectors](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp)
