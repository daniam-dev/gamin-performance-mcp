# Decisions

Short records of design choices with trade-offs. Add new entries at the end.

## Official Personal API, read-only

Use only Garmin's Personal API key exchange and allowlisted GET requests on a fixed HTTPS host, with no redirects or process proxies. Unofficial web-session clients would expose more data but break more often and fall outside Garmin's terms. See [architecture](architecture.md).

## Local stdio server with the client's own model

The server runs on the athlete's machine over `stdio`, and the MCP client supplies the AI model, so the model provider stays interchangeable. A remote Streamable HTTP adapter is deferred until per-account authorization and Garmin's terms for that use are settled. See [architecture](architecture.md#future-remote-transport).

## No local cache or database

Activities and wellness data are fetched on demand and kept in memory only for the call. This keeps personal records off disk at the cost of repeated requests and Garmin's offset-pagination effects on long scans.

## Deterministic calculations in Python

Volume, pace, matched-HR comparisons, recovery baselines and splits are computed in code with documented formulas, minimum samples and units. The model interprets the results instead of computing them. See [sports science](sports-science.md).

## Kilometer splits from the original FIT

The Personal API has no laps or streams route, so splits come from decoding the original FIT in memory with Garmin's FIT SDK. Only computed results are returned. Files without a single timestamped session are rejected with `fit_unavailable`.

## User configuration outside the code

Installed copies read the key and athlete profile from `GARMIN_CONFIG_DIR` (`~/.garmin-performance-mcp`), so updating or reinstalling the code never touches them. A checkout reads `.env` and the ignored `athlete.yaml` in its working directory.

## Install from a Git clone for any client (2026-12-17)

The project moved from Codex to Claude Code. The Codex plugin was replaced with a Claude Code plugin marketplace in `.claude-plugin/` and a generic `uv run --project <clone>` configuration that works in any client able to start a local `stdio` server. Listing in Anthropic's plugin directory is not planned until the plugin has been used locally for a while. `uvx` from a `git+https` URL is not offered because this repository uses SHA-256 Git objects, which uv's Git cache cannot fetch.
