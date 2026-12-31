---
name: garmin-training
description: Set up or update the installed local Garmin Performance MCP plugin, or use it to personalize running and strength training.
---

# Garmin training

Use the MCP server supplied by this plugin. Its user files live in `~/.garmin-performance-mcp`.

For setup, call `get_data_capabilities` to check that the server starts. If the athlete needs to connect Garmin, direct them to create their own [Garmin Personal API key](https://connect.garmin.com/app/settings/personalApiToken) and put the key on one line in `~/.garmin-performance-mcp/garmin-api-key.txt` using a local editor. If neither that file nor an older `garmin-api-key` exists, you can create the folder and open the empty file for them. Keep the key out of chat and shell commands. Leave reading the key to the server. Ask the athlete to start a new local chat after changing the key, then verify the connection with a read-only activity request if they want to check it. If the server is unavailable, check that `uv` is on the application's `PATH`.

To update, run `claude plugin marketplace update garmin-performance`, then `claude plugin update garmin-performance-mcp@garmin-performance`, and ask the athlete to restart the app. If the `claude` command is missing, point them to `/plugin` → **Marketplaces**, where they can also turn on auto-update. An update leaves the key, profile and saved readings unchanged.

For personalized coaching, call `get_athlete_context` before asking for the athlete's goal, usual availability or strength schedule. If the profile is empty, offer the get-to-know session in the `get_to_know_me` prompt. Ask only for details relevant to their request. Save the durable details the athlete provides or confirms with the `save_athlete_profile` tool, which merges them into `~/.garmin-performance-mcp/athlete.yaml` and leaves an invalid file unchanged. Keep Garmin observations and temporary changes out of the profile. Call `get_athlete_context` again to verify the update.
