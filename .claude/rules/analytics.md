---
paths:
  - "src/garmin_performance_mcp/analytics.py"
  - "src/garmin_performance_mcp/service.py"
  - "src/garmin_performance_mcp/fit_splits.py"
  - "src/garmin_performance_mcp/coaching.py"
  - "docs/sports-science.md"
  - "docs/coaching-instructions.md"
---

# Calculations and coaching guidance

- Calculations must be deterministic and unit-explicit (m, s, km, bpm, ms). Name units in field names.
- Missing measurements stay `null`. Never impute them silently or treat them as zero.
- Every formula, threshold and minimum sample goes in `docs/sports-science.md` with its source. Label project heuristics as heuristics and Garmin values as estimates.
- Keep `METHODS` and `COACHING` in `coaching.py` consistent with `docs/sports-science.md` and `docs/coaching-instructions.md`.
- Add a synthetic regression test for every boundary or bug fix.
