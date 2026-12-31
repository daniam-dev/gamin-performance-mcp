# Decisions

Short records of design choices with trade-offs. Add new entries at the end.

## Official Personal API, read-only

Use only Garmin's Personal API key exchange and allowlisted GET requests on a fixed HTTPS host, with no redirects or process proxies. Unofficial web-session clients would expose more data but break more often and fall outside Garmin's terms. See [architecture](architecture.md).

## Local stdio server with the client's own model

The server runs on the athlete's machine over `stdio`, and the MCP client supplies the AI model, so the model provider stays interchangeable. A remote Streamable HTTP adapter is deferred until per-account authorization and Garmin's terms for that use are settled. See [architecture](architecture.md#future-remote-transport).

## No local cache or database

Activities and wellness data are fetched on demand and kept in memory only for the call. This keeps personal records off disk at the cost of repeated requests and Garmin's offset-pagination effects on long scans. The athlete-entered body log below is the one exception, and it holds only what the athlete chooses to save.

## Deterministic calculations in Python

Volume, pace, matched-HR comparisons, recovery baselines and splits are computed in code with documented formulas, minimum samples and units. The model interprets the results instead of computing them. See [sports science](sports-science.md).

## Kilometer splits from the original FIT

The Personal API has no laps or streams route, so splits come from decoding the original FIT in memory with Garmin's FIT SDK. Only computed results are returned. Files without a single timestamped session are rejected with `fit_unavailable`.

## User configuration outside the code

Installed copies read the key and athlete profile from `GARMIN_CONFIG_DIR` (`~/.garmin-performance-mcp`), so updating or reinstalling the code never touches them. A checkout reads `.env` and the ignored `athlete.yaml` in its working directory.

## Install from a Git clone for any client (2026-12-17)

The project moved from Codex to Claude Code. The Codex plugin was replaced with a Claude Code plugin marketplace in `.claude-plugin/` and a generic `uv run --project <clone>` configuration that works in any client able to start a local `stdio` server. Listing in Anthropic's plugin directory is not planned until the plugin has been used locally for a while. `uvx` from a `git+https` URL is not offered because this repository uses SHA-256 Git objects, which uv's Git cache cannot fetch.

## Local log for readings from other scales (2026-12-18)

Many athletes own a smart scale that does not sync to Garmin Connect. Writing their readings to Garmin would break the read-only rule, so `record_body_measurement` and `delete_body_measurement` write only to `body-measurements.json` next to the athlete profile (`GARMIN_BODY_LOG_FILE` overrides the path). These are the first tools that change local state; they are marked non-read-only and destructive, because saving a reading with an existing date and time replaces it, so clients can ask before running them. The log is plain JSON that the athlete can read, back up or delete. It is capped at 2 MiB and 5,000 entries, values are rounded to two decimals, and writes go through a synced temporary file and an atomic replace. An invalid log is left untouched; with `source="all"` the Garmin result is still returned with the error. Like the profile, the log lives in `GARMIN_CONFIG_DIR`, which installed copies set; a checkout without it uses the working directory, whose `.gitignore` covers the log. Two server processes writing at once can lose one update, because the lock is per process; the server is meant to run once per user. The model reads a screenshot and must confirm the values with the athlete before saving, since transcription errors are possible. `get_body_composition` summarizes Garmin and athlete-entered readings separately, because different scales' estimates are not interchangeable.

## Profile saved by the server, not the client's memory (2026-12-18)

The athlete profile used to be written by the client, which needs file access that chat apps such as Claude Desktop do not give. `save_athlete_profile` now merges confirmed sections into the same `athlete.yaml` through the shared atomic write. The MCP cannot write to a client's own memory, and that memory differs between clients and is not readable by the server. A local file works the same in every client, stays under the athlete's control, and is what `get_athlete_context` already reads. The trade-off is that saving rewrites the YAML and drops comments added by hand. The `get_to_know_me` prompt runs the first interview, reading Garmin data before asking, and confirms the summary before saving. The profile gained `target_events`, `health_considerations`, an optional `birth_year`, and strength experience and equipment, all in the athlete's own words. Each save keeps the replaced file as `athlete.yaml.bak`, and profile text is limited to one plain line so it cannot imitate structure when it is returned to the model. A checkout without `GARMIN_CONFIG_DIR` writes the profile in the working directory, as it already read it from there; installed copies always set the directory.

## Local FIT files for workouts (2026-12-19)

The athlete asked for workouts that reach the watch. The Personal API has no route for creating or scheduling workouts, and Garmin's Training API, which has one, is offered only to business programs (see [capabilities](garmin-capabilities.md)). Unofficial web-session libraries can upload workouts but were ruled out above. `create_workout_file` therefore encodes the workout with Garmin's FIT SDK and writes it to `GARMIN_CONFIG_DIR/workouts` (`GARMIN_WORKOUT_DIR` overrides the path), and the athlete copies it to the watch over USB. Garmin still receives only GET requests. Each call writes a new file and never replaces one: the synced temporary file is published with a hard link, which fails on an existing name even across processes, and the next numbered name is tried. The tool is therefore marked non-read-only, non-destructive and non-idempotent. The folder is capped at 500 files, a workout at 50 FIT steps, and repeat blocks cannot be nested. Range checks on targets catch typos and are hard errors; a narrow band, a heart rate above the profile's known maximum or a missing warm-up or cool-down returns a warning, because the athlete or coach may intend it. The response returns the file name and the folder relative to the home directory, so the account name does not reach the model provider. Validation errors name the field and the rule but never the rejected value. The model must confirm the workout with the athlete before saving it. The cost is a manual copy step, and the workout does not appear in the Garmin Connect calendar.

Strength sessions were added the same day, because the athlete ranks them among the most useful workouts on the watch. Exercises must come from Garmin's catalogue in the FIT SDK profile, chosen with `find_exercises`, since the watch identifies an exercise by category and number and shows its own title; free-text names would not be recognized. Thirty-two names appear in more than one category, so a step gives both. Sets are repeat blocks of an exercise and its rest, which is how the FIT format expresses repetition. Strength steps take open targets only, and load is optional because a bodyweight exercise or an unknown load is common.

## Running dynamics without a form score (2026-12-31)

The athlete asked for every curve Garmin shows and for evidence-based advice on technique. `get_activity_splits` already downloads the original FIT, so it now averages those curves by kilometer and by half instead of adding a tool that would download the file again. The cost is a larger response. Raw samples stay out of it.

The server reports values and coverage and does not label them good or bad. Garmin's colour gauges compare the athlete with other runners, and the [evidence](sports-science.md#running-dynamics-from-fit) supports no cut-off that applies to everyone. Interpretation is left to the coaching guidance, which compares the athlete with their own similar runs and asks for the strength of the evidence behind each suggestion.

## Install through the desktop app and update by commit (2026-12-31)

The README used to start with uv, Git, a key file and a JSON file. It now starts with one prompt for the Code tab of the Claude desktop app, because Claude can install the tools and the plugin there and the athlete only creates the Garmin key. One generic path, a Git clone and one MCP settings entry, covers every other app, including the normal chat in Claude Desktop. Plugin buttons and terminal commands appear only in the page the assistant reads, as a fallback.

`plugin.json` no longer sets `version`. With a fixed `0.1.0`, `claude plugin update` reported that the plugin was current and kept the old code. Without the field Claude Code uses the commit, so nobody has to remember a version bump. The cost is that every push to `main` is a release, so `main` must stay usable.

The key file can be `garmin-api-key.txt`, because Notepad adds that extension and Windows hides it. If both names hold different keys the server stops with an error instead of guessing which one is current.
