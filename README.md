# Garmin Performance MCP

Read Garmin activities and wellness data through a local MCP server. Python calculates training volume, pace, comparable-effort trends and recovery baselines. Any MCP client that can start a local `stdio` server interprets the results with its own AI model. The server uses the official Garmin Personal API.

## Supported clients

The server runs on your computer and talks to the client over `stdio`, so only clients that start local processes can use it.

| Client | Works | How |
| --- | --- | --- |
| Claude Code (terminal, desktop app Code tab, IDE extensions) | Yes | [Claude Code plugin](#claude-code-plugin), or open a session in a checkout |
| Claude Desktop chat (Windows or macOS app) | Yes | [Claude Desktop chat](#claude-desktop-chat) |
| Other MCP clients that start local servers | Usually | [Other MCP clients](#other-mcp-clients) |
| claude.ai in a browser, Claude mobile apps | No | These only connect to remote MCP servers |

## Install

**Fastest way:** copy the prompt in [Install with your AI assistant](docs/install-with-ai.md) into Claude Code or any AI chat. Claude Code runs the steps after you approve each command; a chat-only assistant explains them and gives you one command at a time. The manual steps follow.

### 1. Prepare uv and the Garmin key

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and [Git](https://git-scm.com/downloads). Run `uv --version` in a new terminal to check that the client will find `uv` on its `PATH`.
2. Create your own [Garmin Personal API key](https://connect.garmin.com/app/settings/personalApiToken). Garmin displays it once.
3. Create the directory `~/.garmin-performance-mcp` (on Windows, `%USERPROFILE%\.garmin-performance-mcp`; open `%USERPROFILE%` in File Explorer). In a local editor, save a file named `garmin-api-key` there containing only the key on one line.

The athlete profile, `athlete.yaml`, is saved in the same directory, outside the installed code, so updates never touch it. After adding or replacing the key, restart the client or open a new chat.

### 2. Connect a client

#### Claude Code plugin

The repository is a Claude Code plugin marketplace. The plugin starts the server in every project and adds a setup skill.

```sh
claude plugin marketplace add daniam-dev/gamin-performance-mcp
claude plugin install garmin-performance-mcp@garmin-performance
```

Claude Code clones `main`, so review the source before installing. To install from a local clone instead, pass its absolute path to `claude plugin marketplace add`. Refresh with `claude plugin marketplace update garmin-performance` and remove with `claude plugin uninstall garmin-performance-mcp`.

#### Claude Desktop chat

1. Clone the repository:

   ```sh
   git clone https://github.com/daniam-dev/gamin-performance-mcp
   ```

2. In the Claude Desktop app, open **Settings → Developer → Edit Config**. This opens `claude_desktop_config.json`, usually in `%APPDATA%\Claude\` on Windows and `~/Library/Application Support/Claude/` on macOS. The Microsoft Store version can keep it under `%LOCALAPPDATA%` instead (one install tested on 2026-12-18 used `%LOCALAPPDATA%\Claude-Data\<package id>\`), so open it with the button rather than by path. If **Developer** is missing, enable it from the window menu with **Help → Troubleshooting → Enable Developer Mode** and restart the app.
3. Add the server under `mcpServers`, replacing the path with the absolute path of your clone. In JSON, write Windows backslashes twice (`C:\\Users\\you\\gamin-performance-mcp`) or use forward slashes.

   ```json
   {
     "mcpServers": {
       "garmin_performance": {
         "command": "uv",
         "args": ["run", "--project", "/path/to/gamin-performance-mcp", "--locked", "--no-dev", "garmin-performance-mcp"],
         "env": { "GARMIN_CONFIG_DIR": "~/.garmin-performance-mcp" }
       }
     }
   }
   ```

4. Quit Claude Desktop completely, including from the system tray or menu bar, and open it again. The Garmin tools appear in the tools menu of a new chat.

If the server fails to start because `uv` is not found, set `"command"` to its absolute path: the output of `(Get-Command uv).Source` in PowerShell or `which uv` on macOS.

#### Other MCP clients

Clone the repository as above and give the client the same command, arguments and `GARMIN_CONFIG_DIR` environment variable. Most clients accept the JSON shape shown for Claude Desktop; clients that use TOML or a settings screen need the same values. Installing straight from a `git+https` URL with `uvx` does not work yet, because this repository uses SHA-256 Git objects.

Update a clone with `git pull`, then restart the client.

### 3. Talk to it

Open a new chat or session and ask in your own words. The client picks the tools. For example:

- "How did my runs go over the last four weeks?"
- "Give me the per-kilometer splits of my last run."
- "Compare my last two easy runs."
- "How is my recovery this week?"
- "How have my weight and body fat changed over the last three months?"
- "Save today's reading from my scale: 72.4 kg, 18.1 % body fat." You can also attach a screenshot of the scale app; Claude reads the values back for you to confirm before saving.

For advice tied to your goals, start with a short get-to-know session: pick the `get_to_know_me` prompt if your client lists prompts, or just say "let's get to know each other" (see [Athlete profile](#athlete-profile)). If a tool reports an error, see [Privacy and troubleshooting](#privacy-and-troubleshooting).

## Run from a checkout

This path is for development. Use Python 3.11 or later and open a shell in the repository.

```sh
uv sync --locked
uv run --locked pytest
```

1. Copy `.env.example` to `.env` and set `GARMIN_API_KEY` in a local editor. Keep the file private and out of Git. You can also supply the key through the process environment.
2. Run the read-only check below. It exchanges the key and asks Garmin for at most one running activity from the last 28 dates. It prints a status message and discards the response data.

```sh
uv run --locked --env-file .env garmin-performance-mcp --smoke
```

Omit `--env-file .env` if you already exported the variable. An accepted empty search still proves the authenticated endpoint works.

Claude Code opened in the checkout starts the server from the project's `.mcp.json`, which runs `uv run --locked --env-file .env python -m garmin_performance_mcp`. No plugin is needed there. The profile is then `athlete.yaml` in the repository root, not the one in `~/.garmin-performance-mcp`. The [MCP Inspector](https://github.com/modelcontextprotocol/inspector) configuration in `.claude/launch.json` lets you call the tools by hand. It needs Node.js.

## Tools

Whether a client surfaces prompts or reads resources depends on that client. For a tool-only client, reference [coaching-instructions.md](docs/coaching-instructions.md) in the assistant's project instructions. Natural-language questions can call tools without naming a prompt.

| Tool | Result |
| --- | --- |
| `get_data_capabilities` | Supported fields and documentation status. Requires no key. |
| `get_athlete_context` | Local goals, target events, training, health considerations and preferences, initially empty. Requires no key. |
| `save_athlete_profile` | Saves the profile sections the athlete gave or confirmed and leaves the rest unchanged. Requires no key. |
| `get_activities` | Paginated summaries with reported HR-zone time when present. Set `running_only=false` for all sports. |
| `analyze_activity` | Session metrics and pace, including power, cadence, running dynamics (vertical oscillation, vertical ratio, ground contact time and balance, stride length), respiration, temperature and stamina when recorded, with optional session-RPE load using athlete-supplied CR10. |
| `get_activity_splits` | Kilometer splits from the original FIT, including pace, heart rate, pulse coverage, net elevation change, power, running dynamics and the last partial kilometer. Also averages each recorded curve over the run and its two halves, and lists metrics without usable data. A final remainder under 50 m gets no split. |
| `compare_activities` | Two to five sessions and flags for type, volume, climbing, mean HR and pauses. |
| `get_running_review` | Weekly or monthly volume up to 366 dates, with an optional matched-HR comparison. |
| `get_recovery_review` | Seven completed dates against the preceding 28 for sleep and overnight HRV, plus recent wellness. |
| `get_heart_rate_zones` | Configured sport-specific zone boundaries and Garmin's input settings. |
| `get_body_composition` | Weight and smart-scale entries (BMI, body fat, body water, muscle and bone mass, visceral fat, metabolic age) for up to 364 dates, default 90. Garmin entries and readings saved from other scales get separate per-metric summaries. `source` selects `all`, `garmin` or `athlete_entered`; `athlete_entered` needs no key. |
| `record_body_measurement` | Saves one reading from a scale that does not sync to Garmin in the local body log. A reading with the same date and time is replaced. Nothing is sent to Garmin. |
| `delete_body_measurement` | Removes one saved reading by date and time from the local body log. |
| `find_exercises` | Searches Garmin's strength exercise catalogue by English words and lists its categories. Requires no key. |
| `create_workout_file` | Saves a structured workout as a FIT file to copy to the watch: runs, rides and walks with heart-rate, zone, pace, speed, power or cadence targets, or strength sessions with Garmin exercises, reps or time, load in kg, rest and sets. Each call writes a new file. Nothing is sent to Garmin. |

Prompts are `get_to_know_me`, `analyze_latest_run`, `review_running_progress` and `recommend_today_training`. Resources are `garmin://coaching`, `garmin://methodology` and `garmin://capabilities`.

- «Analiza mi última carrera y dime qué podría mejorar».
- «Revisa mi técnica en la última carrera: cadencia, oscilación, ratio vertical y contacto con el suelo».
- «Dame los parciales de mi última carrera con ritmo y pulso por kilómetro».
- «¿Voy más rápido a pulsaciones similares en rodajes de unos 8 km?».
- «¿Qué entreno hoy si ayer hice fuerza de piernas?».
- «¿Cómo ha evolucionado mi composición corporal desde que empecé a preparar la media?».
- «Te paso la captura de mi báscula de hoy, guárdala».

## Athlete profile

The first time, run the `get_to_know_me` prompt or say "let's get to know each other". The assistant reads the saved profile and, if Garmin is connected, your recent activities, zones and body composition, so it does not ask what the data already shows. It asks once about warning signs that call for a clinician first, then two or three questions at a time about goals and events, recent running, injuries, strength work, availability and preferences. You can skip any question. Before saving, it summarizes the answers for you to confirm, then saves them with `save_athlete_profile`. The previous version is kept as `athlete.yaml.bak`.

The profile is a local file, not the client's own memory, so it works in any client and chat. The assistant reads it with `get_athlete_context` at the start of a coaching chat. Ask it to update the profile whenever your goals or schedule change. With an installed copy the file is `~/.garmin-performance-mcp/athlete.yaml`. When you run from a checkout, the profile is `athlete.yaml` in the server's working directory and Git ignores it. Saving rewrites the file, so comments you add by hand are not kept.

All profile sections are optional.

- `goals`, `preferences` and `health_considerations` are lists of short text entries. Health considerations are your own description, such as a past injury, not a diagnosis.
- `target_events` lists up to five events, each with optional `name`, `event_date`, `distance_km`, `elevation_gain_m`, `target_time` (`H:MM:SS`, or `M:SS` for short events; quote it in a hand-edited file) and `priority` (`A`, `B` or `C`).
- `training` can contain `running_sessions_per_week` and `strength_sessions_per_week` as counts, `preferred_training_days` as a list, and `availability`, `experience`, `strength_experience` and `equipment` as text. Use `preferences` for constraints such as a minimum number of weekly sessions.
- `athlete` can contain `timezone`, `preferred_language`, `units` and an optional `birth_year`. The defaults are UTC, Spanish and metric units. The timezone sets date defaults and fills missing activity-local time when Garmin supplies a UTC timestamp.

For a manual setup, `GARMIN_CONFIG_DIR` selects a directory containing `garmin-api-key` and `athlete.yaml`. `GARMIN_API_KEY` supplied to the server takes precedence over the key file. `GARMIN_ATHLETE_FILE` selects an explicit profile path. To reuse a checkout profile in an installed copy, copy `athlete.yaml` into the home configuration directory through your local file manager.

### Readings from another scale

If your smart scale does not sync to Garmin Connect, give Claude the numbers or a screenshot and ask it to save them. `record_body_measurement` stores them in `body-measurements.json` in the same directory as the profile (`GARMIN_BODY_LOG_FILE` selects another path). Nothing is sent to Garmin. Claude should read the values back for you to confirm before saving. To fix a reading, save it again with the same date and time. The file is plain JSON that you can back up or delete. Garmin and other-scale readings are summarized separately, because different scales estimate body fat and muscle differently.

## Privacy and troubleshooting

The server keeps the bearer token in memory and requests data on demand. It returns selected metrics, timestamps, activity IDs, and local athlete context when requested. For splits it decodes the original FIT in memory and returns only the computed results. It drops route coordinates, activity titles and notes, device identifiers, and Garmin profile identifiers. A connected AI client may send results to the model provider and retain them in chat history. Review the Personal API terms shown during key creation and your client's processing and retention settings before sending personal records to a model provider. Garmin's public documentation establishes personal access to your own data. It does not settle third-party AI processing. [Garmin Personal API FAQ](https://developer.garmin.com/gc-developer-program/personal/personal-faq/)

To remove local configuration, stop the server and remove the saved key and athlete profile from the configuration location you use. Unset any exported variables. Revoke the Garmin key in your account to invalidate associated tokens. Delete chat copies through the client if needed. The server has no local activity database. Remove `body-measurements.json` to delete readings you saved from another scale, and the `workouts` folder to delete saved workout files.

- `missing_key` means the process has no key. Check `garmin-api-key` for an installed copy or the `GARMIN_API_KEY` environment variable for a checkout.
- `key_rejected` can indicate an invalid, expired or revoked key. Check Garmin Connect and update the local configuration before restarting.
- `rate_limit` means Garmin asked the process to slow down. Wait or retry with a narrower range.
- If a date range is sparse, check device sync and whether the device records that metric. A missing measurement is returned as `null`.
- `fit_unavailable` means Garmin had no original FIT to analyze or the original file was another format. The splits tool requires a single-session FIT with timestamped distance. A low pulse coverage can leave a split's average heart rate empty.
- Daily wellness can substitute the minimum heart rate for resting heart rate. The output labels that ambiguity. Cardiac drift and Garmin VO₂max trends are outside the current toolset.

See [API capabilities](docs/garmin-capabilities.md), [architecture](docs/architecture.md), [sports science](docs/sports-science.md) and [validation status](docs/roadmap.md).
