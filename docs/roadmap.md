# Scope and validation

## Implemented

- Official Personal API key exchange, automatic token renewal, bounded auth and GET requests.
- Local stdio tools for activities, running progress, recovery, heart-rate zone settings and weight with smart-scale body composition, plus a local log for readings from scales that do not sync to Garmin.
- Structured workouts saved as local FIT workout files that the athlete copies to the watch, because the Personal API cannot create workouts. Strength sessions use Garmin's exercise catalogue, searchable with `find_exercises`.
- A Claude Code plugin marketplace and a generic MCP client configuration that install from a Git clone, with user configuration stored outside the code. Earlier packaging as a Codex plugin was replaced.
- On-demand original FIT decoding for kilometer pace, heart rate, power, net elevation change and running dynamics, with whole-run and half-by-half averages and measurement coverage. Activity summaries add vertical ratio, left ground contact balance, respiration, temperature, stamina and impact load.
- Coaching prompts, a methodology resource and a local athlete profile that the assistant fills during a get-to-know session (`get_to_know_me`) and saves with `save_athlete_profile`.
- Public Garmin capability mapping, scientific methods and project agents for review.

## Validation

Automated tests use synthetic Garmin responses to cover authentication, retries, response size limits, pagination, missing measurements, aggregation, matched-HR windows and boundaries, recovery, configuration limits, tool input validation and MCP contracts. On 2026-12-17, 71 tests covered 88% of the package lines. Python SDK stdio tests exercise current and legacy protocol modes, including reading an empty profile and reloading it after a client-side edit. Codex CLI 0.171.0 on Windows discovered the tools, called the capabilities tool, and listed and read the Markdown resources through an ephemeral App Server configuration. Python SDK tests rendered the prompts. Codex prompt rendering and training recommendations have yet to be verified.

On 2026-12-16, a write-enabled local Codex CLI 0.171.0 chat on Windows used GPT-6.2 Sol and the stdio MCP to read an empty profile, save synthetic coaching details, and read them back in the same chat.

On 2026-12-16, Windows Codex CLI 0.171.0 and 0.178.0-alpha.5 installed the former Codex plugin from a synthetic Git source. App Server discovered nine tools in the local environment over stdio, read an empty profile, and reloaded a synthetic profile saved outside the cache. Ignored files in the source checkout stayed out of the installed package.

On 2026-12-16, an authenticated account verified the activity smoke command, activity detail and the original FIT download. The Python SDK stdio client called `get_activity_splits` and returned full and partial kilometer splits with timer-based pace and recorded pulse for one real run. Account-specific recovery coverage remains to be verified.

The weight and body composition route (`get_body_composition`, added on 2026-12-18) is documented and covered by synthetic tests only (82 tests passed on 2026-12-18). A live check must confirm the weight unit (Swagger says kg) and the units of `muscleMass` and `boneMass`, which Swagger leaves unstated.

The local body log (`record_body_measurement`, `delete_body_measurement` and `get_body_composition` with `source`, added on 2026-12-18) is covered by synthetic tests and a Python SDK stdio test that saves an entry and reads it back (95 tests passed on 2026-12-18). Saving readings from a screenshot in Claude Desktop has not been tried yet.

The get-to-know prompt and `save_athlete_profile` (added on 2026-12-18) are covered by synthetic tests and a Python SDK stdio test that saves a profile, merges it with an existing one and reads it back (104 tests passed on 2026-12-18). A full interview in Claude Desktop or Claude Code has not been run yet.

Workout files (`create_workout_file`, added on 2026-12-19) are covered by synthetic tests that decode each file with Garmin's FIT SDK, and by a Python SDK stdio test that saves a run and a strength session found with `find_exercises` and checks a rejected input (196 tests passed on 2026-12-19). The cardio encoding follows Garmin's C# workout cookbook; Garmin publishes no strength example, so the strength encoding rests on the SDK profile. No file has been copied to a watch yet, so device acceptance of each target type, reps steps, loads, exercise titles, folded names and repeat steps is unverified. The Personal API's lack of workout write routes was checked against the Swagger on 2026-12-19.

Running dynamics in activity summaries and `get_activity_splits` (added on 2026-12-31) are covered by synthetic tests only, including a FIT encoded and decoded with Garmin's SDK (211 tests passed on 2026-12-31). A live check must confirm that `verticalRatio` and `groundContactBalanceLeft` arrive as percentages, that FIT cadence doubles to Garmin Connect's steps/min, and which foot the FIT balance describes. Power from third-party developer fields is not read.

The copy-paste install prompt in [install-with-ai.md](install-with-ai.md) (added on 2026-12-18) was shortened on 2026-12-31 and has not been run end to end by an assistant yet. Its commands were checked on Windows on 2026-12-18: `garmin-performance-mcp --help` runs from a clone, and the `claude mcp add` syntax matches the installed Claude Code CLI help.

On 2026-12-31, the Claude Code CLI 2.1.358 on Linux added the marketplace and installed the plugin from GitHub, and the installed copy started with `uv run --isolated` and reported `missing_key` without a key. Against a local mirror of the repository, `claude plugin update` ignored a new commit while `plugin.json` had a fixed version and installed each new commit once the field was removed.

Still to check in Claude Code: tool calls over the plugin and the project `.mcp.json`, the athlete-profile flow, and the plugin on Windows and macOS, including the desktop app's plugin screens and auto-update. `uvx --from git+https://…` fails against this repository because uv's Git cache cannot fetch SHA-256 repositories; a plain `git clone` followed by `uv run --project` works (checked on 2026-12-17 with uv 0.13.16 and Git 2.52 on Windows, without a key).

## Deferred

An authenticated Streamable HTTP entry point and client-specific mobile verification are described in [architecture](architecture.md#future-remote-transport).

Chronological lap export, pace stability and heart-rate drift need trustworthy sample timing, pauses and workload context. Garmin historical VO₂max is documented but needs a live schema check before exposing its estimate series. Strict resting-HR trends would need a separate per-date endpoint and additional requests. Multi-session intensity aggregation needs evidence that zone definitions were stable over the selected sessions. Device inventories, Training Readiness and recovery time have no public Personal API contract identified for this version.
