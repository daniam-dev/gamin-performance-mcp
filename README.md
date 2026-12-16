# Garmin Performance MCP

Read Garmin activities and wellness data through a local MCP server. Python calculates training volume, pace, comparable-effort trends and recovery baselines. Codex or another MCP client interprets the results. The server uses the official Garmin Personal API. The MCP client supplies the AI model.

## Install in local Codex

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and make sure `uv --version` works on the `PATH` used to start Codex. Add the repository's marketplace and install the plugin in Codex desktop or the CLI.

```sh
codex plugin marketplace add daniam-dev/gamin-performance-mcp
codex plugin add garmin-performance-mcp@garmin-performance
```

Open a new **local** chat and ask Codex to set up Garmin Performance. The setup skill can check that the server starts before you connect Garmin. Create your own [Garmin Personal API key](https://connect.garmin.com/app/settings/personalApiToken), then put only the key on one line in `~/.garmin-performance-mcp/garmin-api-key` using a local editor. In Windows File Explorer, open `%USERPROFILE%` to find or create `.garmin-performance-mcp`. Start a new local chat after adding or replacing the key so the server reads it.

The installed plugin starts the server over `stdio`. Its files come from a clean Git clone of `main`. Review the source before installation and use `codex plugin marketplace upgrade garmin-performance` to refresh it. The local key and athlete profile are stored in your home directory outside the plugin cache. If you also use the checkout setup, select the installed plugin's Garmin training skill for its home profile. If Codex cannot write there, open `~/.garmin-performance-mcp` as the local workspace for setup.

## Run from a checkout

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and use Python 3.11 or later. Open a shell in the repository.

```sh
uv sync --locked
uv run --locked pytest
```

1. Open [Garmin Personal API Keys](https://connect.garmin.com/app/settings/personalApiToken) while signed in. Review the terms shown there, create a key, and save it locally. Garmin displays it once.
2. Copy `.env.example` to `.env`. Set `GARMIN_API_KEY` in a local editor. Keep the file private and out of Git. You can also supply the key through the process environment.
3. Run the read-only check below. It exchanges the key and asks Garmin for at most one running activity from the last 28 dates. It prints a status message and discards the response data.

```sh
uv run --locked --env-file .env garmin-performance-mcp --smoke
```

Omit `--env-file .env` if you already exported the variable. An accepted empty search still proves the authenticated endpoint works.

## Connect an MCP client

Run `uv run --locked --env-file .env garmin-performance-mcp` to start the server over `stdio`. For Codex, merge this section into its MCP configuration. Set `cwd` to your absolute repository path and set `command` to the absolute path to `uv` if Codex cannot locate it.

```toml
[mcp_servers.garmin_performance]
command = "uv"
args = ["run", "--locked", "--env-file", ".env", "garmin-performance-mcp"]
cwd = "C:/path/to/garmin-performance-mcp"
tool_timeout_sec = 120
```

If Codex itself inherits `GARMIN_API_KEY`, remove the two `--env-file` arguments and add `env_vars = ["GARMIN_API_KEY"]`. Open a new Codex session after changing the configuration. In other clients, create a local **stdio** server using the same command, arguments and working directory. Some hosts only support remote MCP. [Codex MCP setup](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)

Whether a client surfaces prompts or reads resources depends on that client. For a tool-only client, reference [coaching-instructions.md](docs/coaching-instructions.md) in the assistant's project instructions. Natural-language questions can call tools without naming a prompt.

| Tool | Result |
| --- | --- |
| `get_data_capabilities` | Supported fields and documentation status. Requires no key. |
| `get_athlete_context` | Local goals, training and preferences, initially empty. Requires no key. |
| `get_activities` | Paginated summaries with reported HR-zone time when present. Set `running_only=false` for all sports. |
| `analyze_activity` | Session metrics and pace, with optional session-RPE load using athlete-supplied CR10. |
| `get_activity_splits` | Kilometer splits from the original FIT, including pace, heart rate, pulse coverage and the last partial kilometer. |
| `compare_activities` | Two to five sessions and flags for type, volume, climbing, mean HR and pauses. |
| `get_running_review` | Weekly or monthly volume up to 366 dates, with an optional matched-HR comparison. |
| `get_recovery_review` | Seven completed dates against the preceding 28 for sleep and overnight HRV, plus recent wellness. |
| `get_heart_rate_zones` | Configured sport-specific zone boundaries and Garmin's input settings. |

Prompts are `analyze_latest_run`, `review_running_progress` and `recommend_today_training`. Resources are `garmin://coaching`, `garmin://methodology` and `garmin://capabilities`.

- «Analiza mi última carrera y dime qué podría mejorar».
- «Dame los parciales de mi última carrera con ritmo y pulso por kilómetro».
- «¿Voy más rápido a pulsaciones similares en rodajes de unos 8 km?».
- «¿Qué entreno hoy si ayer hice fuerza de piernas?».

## Athlete profile

Start a local Codex chat and ask for personalized training advice. Codex reads the profile through `get_athlete_context` and asks for any planning details it still needs. The installed plugin saves the goals and usual schedule you provide in `~/.garmin-performance-mcp/athlete.yaml`. When you run from a checkout, the profile is `athlete.yaml` in the server's working directory and Git ignores it. The profile starts empty, and the MCP rereads it on each call.

All profile sections are optional.

- `goals` and `preferences` are lists of short text entries.
- `training` can contain `running_sessions_per_week` and `strength_sessions_per_week` as counts, `preferred_training_days` as a list, and `availability` and `experience` as text. Use `preferences` for constraints such as a minimum number of weekly sessions.
- `athlete` can contain `timezone`, `preferred_language` and `units`. The defaults are UTC, Spanish and metric units. The timezone sets date defaults and fills missing activity-local time when Garmin supplies a UTC timestamp.

For a manual setup, `GARMIN_CONFIG_DIR` selects a directory containing `garmin-api-key` and `athlete.yaml`. `GARMIN_API_KEY` supplied to the server takes precedence over the key file. `GARMIN_ATHLETE_FILE` selects an explicit profile path. To reuse a checkout profile in the plugin, copy `athlete.yaml` into the home configuration directory through your local file manager.

## Privacy and troubleshooting

The server keeps the bearer token in memory and requests data on demand. It returns selected metrics, timestamps, activity IDs, and local athlete context when requested. For splits it decodes the original FIT in memory and returns only the computed results. It drops route coordinates, activity titles and notes, device identifiers, and Garmin profile identifiers. A connected AI client may send results to the model provider and retain them in chat history. Review the Personal API terms shown during key creation and your client's processing and retention settings before sending personal records to a model provider. Garmin's public documentation establishes personal access to your own data. It does not settle third-party AI processing. [Garmin Personal API FAQ](https://developer.garmin.com/gc-developer-program/personal/personal-faq/)

To remove local configuration, stop the server and remove the saved key and athlete profile from the configuration location you use. Unset any exported variables. Revoke the Garmin key in your account to invalidate associated tokens. Delete chat copies through the client if needed. The server has no local activity database.

- `missing_key` means the process has no key. Check `garmin-api-key` for a plugin install or the `GARMIN_API_KEY` environment variable for a checkout.
- `key_rejected` can indicate an invalid, expired or revoked key. Check Garmin Connect and update the local configuration before restarting.
- `rate_limit` means Garmin asked the process to slow down. Wait or retry with a narrower range.
- If a date range is sparse, check device sync and whether the device records that metric. A missing measurement is returned as `null`.
- `fit_unavailable` means Garmin had no original FIT to analyze or the original file was another format. The splits tool requires a single-session FIT with timestamped distance. A low pulse coverage can leave a split's average heart rate empty.
- Daily wellness can substitute the minimum heart rate for resting heart rate. The output labels that ambiguity. Cardiac drift and Garmin VO₂max trends are outside the current toolset.

See [API capabilities](docs/garmin-capabilities.md), [architecture](docs/architecture.md), [sports science](docs/sports-science.md) and [validation status](docs/roadmap.md).
