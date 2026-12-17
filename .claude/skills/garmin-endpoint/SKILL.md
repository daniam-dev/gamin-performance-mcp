---
name: garmin-endpoint
description: Add or change a Garmin Personal API route or field, verifying it against the official Swagger and recording it in the capabilities document.
---

# Garmin endpoint

1. Find the route in the [Personal Swagger](https://developer.garmin.com/gc-developer-program/personal/swagger-docs). Note the method, parameters, defaults, range limits, response DTO, units and nullable fields. Cross-check authentication with the [official client](https://github.com/garmin/connect-personal-api-python) and the [FAQ](https://developer.garmin.com/gc-developer-program/personal/personal-faq/). Delegate this research to the `garmin-api-specialist` agent when it is broad.
2. Add or update the row in `docs/garmin-capabilities.md` with its status: Documented, Experimentally verified, Unsupported or Unknown.
3. Add the route to the GET allowlist in `garmin.py`. Put paging and shape handling in `data.py` and the metric projection in `models.py`, keeping only the fields the tool needs.
4. Write tests with synthetic payloads and `httpx.MockTransport`, including missing fields, empty and 204 responses, and range limits.
5. Ask the `security-reviewer` agent to review the change, then run `/verify`.
6. If Dani agrees, confirm the live shape with `/live-smoke` and update the status in the capabilities document.
