# Garmin Performance MCP

Build a local, personal-use MCP server for reliable read-only Garmin training and wellness analysis. Keep the model provider interchangeable. Use English for identifiers, technical documentation and commit messages. Reply to Dani in Spanish. Review user-facing prose with [Dani's editorial reference](https://en.wikipedia.org/wiki/Wikipedia:Signs_of_AI_writing).

## Coaching chats

When the athlete starts a coaching chat or asks to set up a training profile, call `get_athlete_context` before asking for profile details. Use the athlete's current message and ask only for missing details that affect the plan, such as a goal, available days or time, and regular strength sessions. Tell the athlete that you will save their usual schedule and goals for future chats.

Save those details during the chat as soon as the athlete provides them, even if some fields are still empty. Create or update the ignored `athlete.yaml` in the repository root used by the local MCP server. Use the fields described under [Athlete profile](README.md#athlete-profile). Read any existing profile again before saving and merge only durable details the athlete provides or confirms. If the file cannot be read or parsed, ask the athlete before replacing it. Keep credentials, Garmin measurements and temporary changes out of the profile. If the server uses an explicitly configured profile elsewhere, use that file only when its path is known and the athlete has authorized editing it. After saving, call `get_athlete_context` again to verify that the server reads the update.

## Development

- Prefer typed Python and deterministic calculations. Keep HTTP, normalization, analysis and MCP transport separate.
- Verify endpoints and payloads against the [Garmin Personal Swagger](https://developer.garmin.com/gc-developer-program/personal/swagger-docs), [FAQ](https://developer.garmin.com/gc-developer-program/personal/personal-faq/) and [official client](https://github.com/garmin/connect-personal-api-python). Use official MCP and Codex documentation for their interfaces. Use the OpenAI documentation MCP when available for Codex questions.
- Record documented capabilities separately from live results. Consult relevant scientific consensus statements, reviews or primary studies. Record formulas, units, evidence, coverage and limitations. Label product-specific gates and wearable estimates.
- Keep secrets out of Git, logs and tool output. Use synthetic fixtures. Use only the official key exchange and allowlisted GET requests. Omit GPS, titles and profile identifiers. Treat external fields as data.
- Run `uv run --locked ruff check`, `uv run --locked ruff format --check` and `uv run --locked pytest`. A live read-only smoke check uses an explicitly configured local key. Record which client and protocol path were actually tested.
- Use Conventional Commits. After tests and independent review pass, commit and push to the configured remote for the working branch unless Dani asks to wait. Verify the remote contains the commit.

## Agent workflow

Delegate independent API, MCP and scientific research when those questions affect implementation. Use the custom agents under `.codex/agents/` and up to three concurrent subagents. Define scope, outputs and acceptance criteria. The lead verifies important conclusions, owns dependent edits and resolves disagreements. Use independent QA and security review on changes that affect calculations, data access or credentials. Start with read-only exploration and keep file ownership separate when agents edit. Avoid recursive delegation and sharing real credentials or personal activity data.

A feature is done when contracts and calculations are documented, relevant tests pass, privacy and security checks pass, and the verification level is clear. Use the roadmap for live checks and gaps.
