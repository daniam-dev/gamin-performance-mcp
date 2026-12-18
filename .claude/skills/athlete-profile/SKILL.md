---
name: athlete-profile
description: Start a coaching chat or set up the athlete's training profile in this checkout, saving durable goals and schedule to athlete.yaml.
---

# Athlete profile

1. Call the `get_athlete_context` MCP tool before asking for profile details.
2. Use the athlete's current message. Ask only for missing details that affect the plan, such as a goal, available days or time, and regular strength sessions. Tell the athlete that you will save their usual schedule and goals for future chats.
3. For a first session, follow the `get_to_know_me` MCP prompt. Save details as soon as the athlete confirms them, even if some fields are still empty, with the `save_athlete_profile` MCP tool. It merges sections into the ignored `athlete.yaml` in the repository root; its fields are described in the [README profile section](../../../README.md#athlete-profile).
4. Merge only durable details the athlete provides or confirms. The tool leaves an unreadable or invalid file unchanged; ask the athlete before replacing such a file by hand.
5. Keep credentials, Garmin measurements and temporary changes out of the profile.
6. If the server uses a profile elsewhere (`GARMIN_ATHLETE_FILE` or `GARMIN_CONFIG_DIR`), edit that file only when its path is known and the athlete has authorized it.
7. Call `get_athlete_context` again to verify that the server reads the update.
