# Install with your AI assistant

**If you want to install it:** copy the short prompt in the [README](https://github.com/daniam-dev/gamin-performance-mcp/blob/main/README.md#1-let-claude-do-it) into the **Code** tab of the Claude desktop app, or into Claude Code. If your assistant cannot open links, paste this whole page instead. An assistant that cannot run commands will give them to you one at a time.

The rest of this page is written for the assistant.

## Rules

- Reply in the user's language, in plain words. Assume they have never used a terminal. Start with a short summary of what will happen, then go one step at a time.
- Before each command, say in one sentence what it does. Get their agreement before you install a program or change a settings file. Back up a settings file before you edit it and keep everything already in it.
- If you cannot run commands on their computer, give one command at a time for their operating system, say where to type it and what they should see, and wait.
- Never ask for, read, print or copy the Garmin key, the Garmin password or a token. You may check only that the key file exists and is not empty, by its size: `test -s <file>`, or `(Get-Item <file>).Length` in PowerShell.
- Check before you install: skip any step that is already done.

## Steps

### 1. Tools

Run `uv --version` and `git --version`. If one is missing, install it with the official method from [docs.astral.sh/uv](https://docs.astral.sh/uv/getting-started/installation/) or [git-scm.com](https://git-scm.com/downloads). A new terminal finds a tool you just installed; the app itself finds it after a full restart.

### 2. The server

Ask where they want to talk to it, unless they already said. The Code tab and the normal chat are set up separately, and they can have both.

**Claude Code, or the Code tab of the desktop app.** Install the plugin:

```sh
claude plugin marketplace add daniam-dev/gamin-performance-mcp
claude plugin install garmin-performance-mcp@garmin-performance
```

If the `claude` command does not exist, which can happen with only the desktop app, guide them through [Install with buttons](https://github.com/daniam-dev/gamin-performance-mcp/blob/main/README.md#install-with-buttons).

**Claude Desktop, normal chat.**

1. Clone `https://github.com/daniam-dev/gamin-performance-mcp` into a folder in their home directory and note its full path.
2. Check that it runs: `uv run --project <folder> --locked --no-dev garmin-performance-mcp --help`. The first run downloads packages and can take a minute.
3. Ask them to open **Settings → Developer → Edit Config**, which shows where `claude_desktop_config.json` is. If **Developer** is missing: **Help → Troubleshooting → Enable Developer Mode**, then restart the app. Usual places are `%APPDATA%\Claude\` on Windows and `~/Library/Application Support/Claude/` on macOS. The Microsoft Store version can keep it under `%LOCALAPPDATA%`.
4. Add this inside `mcpServers`, creating that key if needed. Use full paths with forward slashes, and get the path of uv from `(Get-Command uv).Source` in PowerShell or `which uv` on macOS. Check that the file is still valid JSON.

   ```json
   "garmin_performance": {
     "command": "<full path of uv>",
     "args": ["run", "--project", "<folder>", "--locked", "--no-dev", "garmin-performance-mcp"],
     "env": { "GARMIN_CONFIG_DIR": "~/.garmin-performance-mcp" }
   }
   ```

**Another client that starts local servers.** Use the same command, arguments and variable in its own format.

### 3. The Garmin key

1. If `~/.garmin-performance-mcp` already holds a `garmin-api-key.txt` or `garmin-api-key` file that is not empty, skip this step. Otherwise create the folder and `garmin-api-key.txt`, and open the file in a text editor for them:
   - Windows, in PowerShell: `mkdir -Force "$HOME\.garmin-performance-mcp"; notepad "$HOME\.garmin-performance-mcp\garmin-api-key.txt"`
   - macOS: `mkdir -p ~/.garmin-performance-mcp && touch ~/.garmin-performance-mcp/garmin-api-key.txt && open -e ~/.garmin-performance-mcp/garmin-api-key.txt`
2. Ask them to open <https://connect.garmin.com/app/settings/personalApiToken>, sign in, create a key, paste it into that file alone on one line and save. Garmin shows the key once. Remind them not to paste it here.
3. Wait until they say it is saved. Do not open the file again.

### 4. Check it

Ask them to close the app completely (on Windows also from the system tray, on macOS with Cmd+Q), open it again and start a new session with "How did my runs go over the last four weeks?". An answer with their data means it works. For an error, use [troubleshooting](https://github.com/daniam-dev/gamin-performance-mcp/blob/main/README.md#privacy-and-troubleshooting).

With a cloned folder you can test before the restart: set `GARMIN_CONFIG_DIR` to the key folder and run `uv run --project <folder> --locked --no-dev garmin-performance-mcp --smoke`. It asks Garmin for at most one recent run and prints only a status line.

### 5. Finish

Tell them three things:

- Say "let's get to know each other" to set up a training profile, so the advice fits their goals.
- To update later, say "Update the Garmin Performance plugin", or turn on auto-update for `garmin-performance` in `/plugin` → **Marketplaces**. With a cloned folder, run `git pull` in it. Then restart the app. See [Update](https://github.com/daniam-dev/gamin-performance-mcp/blob/main/README.md#update).
- The server runs on this computer, so claude.ai in a browser and the mobile apps cannot use it.
