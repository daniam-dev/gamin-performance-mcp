# Scope and validation

## Implemented

- Official Personal API key exchange, automatic token renewal, bounded auth and GET requests.
- Local stdio tools for activities, running progress, recovery and heart-rate zone settings.
- On-demand original FIT decoding for kilometer pace, heart rate and measurement coverage.
- Coaching prompts, a methodology resource and context from an optional athlete-owned YAML file.
- Public Garmin capability mapping, scientific methods and project agents for review.

## Validation

Automated tests use synthetic Garmin responses to cover authentication, retries, pagination, missing measurements, aggregation, recovery and MCP contracts. Python SDK stdio tests exercise current and legacy protocol modes. Codex CLI 0.171.0 on Windows discovered the tools, called the capabilities tool, and listed and read the Markdown resources through an ephemeral App Server configuration. Python SDK tests rendered the prompts. Codex prompt rendering and model-guided coaching conversations have yet to be verified.

On 2026-12-16, an authenticated account verified the activity smoke command, activity detail and the original FIT download. The Python SDK stdio client called `get_activity_splits` and returned full and partial kilometer splits with timer-based pace and recorded pulse for one real run. Account-specific recovery coverage remains to be verified.

## Deferred

Chronological lap export, pace stability and heart-rate drift need trustworthy sample timing, pauses and workload context. Garmin historical VO₂max is documented but needs a live schema check before exposing its estimate series. Strict resting-HR trends would need a separate per-date endpoint and additional requests. Multi-session intensity aggregation needs evidence that zone definitions were stable over the selected sessions. Device inventories, Training Readiness and recovery time have no public Personal API contract identified for this version.
