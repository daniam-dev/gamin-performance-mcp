# Garmin Performance MCP

Build a local, personal-use MCP server for reliable read-only Garmin training and wellness analysis. Keep the model provider interchangeable. Use English for identifiers, technical documentation and commit messages. Reply to Dani in Spanish. Review user-facing prose with [Dani's editorial reference](https://en.wikipedia.org/wiki/Wikipedia:Signs_of_AI_writing).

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
