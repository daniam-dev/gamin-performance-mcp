---
paths:
  - "tests/**"
---

# Tests

- Use synthetic Garmin payloads and mocked HTTP (`httpx.MockTransport`). Never commit real activity data, FIT files, keys or tokens.
- Cover missing data, boundaries, pagination, retries, unit conversions and output contracts.
- `tests/test_stdio.py` exercises the real MCP protocol over stdio. Extend it when a tool, prompt or resource contract changes.
- Name each regression test after the behaviour it protects.
