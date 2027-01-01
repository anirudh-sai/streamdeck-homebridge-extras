# Claude status (Stream Deck "Claude" action)

`claude_status.py` records what Claude Code is doing, for the Now Playing helper (`GET /claude`, helper 1.71.0) and the Stream Deck Claude action.

Install on the Mac that runs the helper:

```sh
mkdir -p ~/.claude/streamdeck-status
cp tools/claude-status/claude_status.py ~/.claude/streamdeck-status/
```

Then in `~/.claude/settings.json`, run `python3 ~/.claude/streamdeck-status/claude_status.py hook` (use the full path) as a command hook for `SessionStart`, `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `PermissionRequest`, `Notification`, `Stop` and `SessionEnd`, and `... statusline` as the `statusLine` command (it records the 5-hour and weekly plan usage and prints a short line). Sessions started before the hooks were added show up after their next prompt at the earliest; restart them to be sure.
