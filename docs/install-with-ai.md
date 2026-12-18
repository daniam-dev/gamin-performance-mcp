# Install with your AI assistant

Copy the prompt below and paste it into an AI assistant. It walks you through installing Garmin Performance MCP and runs the steps it can.

- **Claude Code** (terminal, desktop app Code tab or IDE extension) can run the commands itself after you approve them. This is the most automated path.
- **A chat-only assistant** (Claude Desktop chat, claude.ai, ChatGPT and others) cannot touch your computer. It explains each step and gives you one command at a time to run yourself.

The assistant never needs your Garmin key or password. You paste the key into a local file yourself, and the prompt tells the assistant not to ask for it.

Review commands before approving them, as with any software you install. The source is public in this repository.

```text
Help me install Garmin Performance MCP, a local MCP server that reads my own Garmin data
through Garmin's official Personal API. Repository:
https://github.com/daniam-dev/gamin-performance-mcp
Read its README (Install section) before you start and follow it when it disagrees with this
message. Reply in my language.

How to work with me
- First tell me in a few lines what we will do, then go one step at a time.
- If you can run commands on my computer, explain each one before running it and wait for my
  approval. If you cannot, give me one command at a time in a code block for my operating
  system, tell me where to run it and what I should see, and wait for me to paste the result.
- Ask which operating system I use if you cannot check it.
- Never ask for, read, print or store my Garmin API key, my Garmin password or any token. Do
  not open, cat or copy the key file. I will put the key in the file myself.
- Never change system settings or install anything without telling me first. Before editing a
  client configuration file, make a backup copy next to it and keep everything already in it.

Steps
1. Check the tools. Run `git --version` and `uv --version`. If one is missing, show me the
   official installer from git-scm.com or docs.astral.sh/uv and, if I agree, install it.
   After installing uv, open a new terminal so it is on the PATH.
2. Get the code. Ask me where to keep it (default: a folder named garmin-performance-mcp in my
   home directory), then `git clone https://github.com/daniam-dev/gamin-performance-mcp <folder>`.
   Note the absolute path of that folder; later steps need it.
3. Check that it runs, without a key:
   `uv run --project <folder> --locked --no-dev garmin-performance-mcp --help`
   The first run downloads Python packages and can take a minute.
4. The Garmin key. Create the directory `~/.garmin-performance-mcp` (on Windows
   `%USERPROFILE%\.garmin-performance-mcp`). Then tell me to:
   a. open https://connect.garmin.com/app/settings/personalApiToken and create a Personal API
      key (Garmin shows it only once);
   b. create a file named exactly `garmin-api-key`, with no extension, in that directory, with
      only the key on one line, using a local text editor. You may open the empty file in an
      editor for me (on Windows: `notepad "%USERPROFILE%\.garmin-performance-mcp\garmin-api-key"`),
      but do not read it afterwards.
   You may check only that the file exists and is not empty, for example by its size.
5. Test the connection. With GARMIN_CONFIG_DIR set to that directory, run
   `uv run --project <folder> --locked --no-dev garmin-performance-mcp --smoke`.
   It asks Garmin for at most one recent run and prints only a status line. If it fails, use the
   error code and the README troubleshooting section; never print the key to debug.
6. Connect my AI client. Ask which one I use.
   - Claude Code: run
     `claude mcp add --scope user garmin_performance -e GARMIN_CONFIG_DIR=~/.garmin-performance-mcp -- uv run --project <folder> --locked --no-dev garmin-performance-mcp`
     or, if I prefer the plugin, the two `claude plugin` commands in the README.
   - Claude Desktop chat: the settings file is `claude_desktop_config.json`. The safest way to
     open it is Settings → Developer → Edit Config. If Developer is missing, enable it with
     the window menu → Help → Troubleshooting → Enable Developer Mode, then restart the app.
     Usual locations: Windows `%APPDATA%\Claude\`, macOS `~/Library/Application Support/Claude/`;
     the Microsoft Store version can keep it under `%LOCALAPPDATA%` instead, so search there if
     the usual one is missing. Add this entry inside "mcpServers" (create that key if needed),
     keeping every existing key, and use the absolute path of uv (`(Get-Command uv).Source` in
     PowerShell, `which uv` on macOS) and of the folder:
       "garmin_performance": {
         "command": "<absolute path of uv>",
         "args": ["run", "--project", "<folder>", "--locked", "--no-dev", "garmin-performance-mcp"],
         "env": { "GARMIN_CONFIG_DIR": "~/.garmin-performance-mcp" }
       }
     In JSON, write Windows backslashes twice. Check that the file is still valid JSON.
   - Another client that starts local stdio servers: use the same command, arguments and
     environment variable in its own configuration format.
7. Restart the client completely (on Windows also quit it from the system tray), open a new
   chat and check that the garmin_performance tools are listed.
8. Finish by telling me to say "let's get to know each other" (or use the get_to_know_me
   prompt) so the assistant can set up my training profile. Remind me that claude.ai in a
   browser and the mobile apps cannot use this local server.
```

## If something goes wrong

- `uv` or `git` not found after installing: open a new terminal, or restart the client so it picks up the new `PATH`. For Claude Desktop, use the absolute path of `uv` in the configuration.
- `missing_key` or `key_rejected`: check the key file name and contents in a local editor, or create a new key in Garmin Connect.
- Claude Desktop shows no Garmin tools: check that the configuration is valid JSON and that the app was quit completely before reopening it.

See [Privacy and troubleshooting](../README.md#privacy-and-troubleshooting) for the full list.
