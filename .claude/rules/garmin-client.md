---
paths:
  - "src/garmin_performance_mcp/garmin.py"
  - "src/garmin_performance_mcp/data.py"
  - "src/garmin_performance_mcp/models.py"
  - "src/garmin_performance_mcp/fit_splits.py"
  - "src/garmin_performance_mcp/config.py"
---

# Garmin client and data access

- Check every route, parameter, unit and range limit against the Personal Swagger before using it, and record it in `docs/garmin-capabilities.md` as Documented, Experimentally verified, Unsupported or Unknown.
- New routes go through the GET allowlist in `garmin.py`. Never add a POST other than the key exchange, and never follow redirects or use process proxies.
- Project only the fields a tool needs into `models.py`. Drop GPS, titles, notes, device and profile identifiers.
- Errors and logs must not include response bodies, headers, tokens or rejected input values.
- Keep size bounds on ZIP and FIT payloads and run decoding off the event loop.
- Changes here need a review by the `security-reviewer` agent.
