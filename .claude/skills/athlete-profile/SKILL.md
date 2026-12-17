---
name: athlete-profile
description: Start a coaching chat or set up the athlete's training profile in this checkout, saving durable goals and schedule to athlete.yaml.
---

# Athlete profile

1. Call the `get_athlete_context` MCP tool before asking for profile details.
2. Use the athlete's current message. Ask only for missing details that affect the plan, such as a goal, available days or time, and regular strength sessions. Tell the athlete that you will save their usual schedule and goals for future chats.
3. Save those details as soon as the athlete gives them, even if some fields are still empty. The profile is the ignored `athlete.yaml` in the repository root, and its fields are described in the [README profile section](../../../README.md#athlete-profile).
4. Read the existing file again before saving and merge only durable details the athlete provides or confirms. If it cannot be read or parsed, ask before replacing it.
5. Keep credentials, Garmin measurements and temporary changes out of the profile.
6. If the server uses a profile elsewhere (`GARMIN_ATHLETE_FILE` or `GARMIN_CONFIG_DIR`), edit that file only when its path is known and the athlete has authorized it.
7. Call `get_athlete_context` again to verify that the server reads the update.
