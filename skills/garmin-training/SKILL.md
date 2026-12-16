---
name: garmin-training
description: Set up the installed local Garmin Performance MCP plugin or use it to personalize running and strength training.
---

# Garmin training

Use the MCP server supplied by this plugin. Its user files live in `~/.garmin-performance-mcp`.

For setup, call `get_data_capabilities` to check that the server starts. If the athlete needs to connect Garmin, direct them to create their own [Garmin Personal API key](https://connect.garmin.com/app/settings/personalApiToken) and put the key on one line in `~/.garmin-performance-mcp/garmin-api-key` using a local editor. Keep the key out of chat and shell commands. Leave reading the key to the server. Ask the athlete to start a new local chat after changing the key, then verify the connection with a read-only activity request if they want to check it. If the server is unavailable, check that `uv` is on the application's `PATH`.

For personalized coaching, call `get_athlete_context` before asking for the athlete's goal, usual availability or strength schedule. Ask only for details relevant to their request. Save the durable details the athlete provides or confirms in `~/.garmin-performance-mcp/athlete.yaml`. Use the [profile fields](../../README.md#athlete-profile) for the YAML shape. Re-read an existing file before merging changes, preserve an unreadable or invalid file, and keep Garmin observations and temporary changes out of the profile. Call `get_athlete_context` again to verify that the server reads the update.

If the chat lacks write access to the profile directory, ask the athlete to open that directory as the local workspace for setup.
