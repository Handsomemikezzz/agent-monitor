<div align="center">

# Agent Status

A macOS menu bar indicator for Claude Code, Codex, Antigravity, T3 Code and Orca sessions.

![macOS 13+](https://img.shields.io/badge/macOS-13%2B-black?logo=apple)
![Claude Code](https://img.shields.io/badge/Claude%20Code-CLI%20%26%20Desktop-D97757)
![Codex](https://img.shields.io/badge/Codex-CLI%20%26%20app-412991)
![Antigravity](https://img.shields.io/badge/Antigravity-experimental-4285F4)
![Orca](https://img.shields.io/badge/Orca-chat%20%26%20terminal-2C7A7B)

<img src="docs/images/menu-bar.png" width="340" alt="The menu bar badge in a light and a dark menu bar: one pill of a yellow block with 1, a green block with 2 and a blue block with 2">

</div>

The badge shows how many sessions are in each state:

| | |
|---|---|
| 🟡 **Needs you** | waiting for an approval, an answer or a plan review |
| 🟢 **Running** | working right now |
| 🔵 **Unread** | finished, and you haven't looked at it yet |

Click the badge to open the panel. Click a session to jump back to its app or terminal. Orca chats and terminals appear together under **Orca** in the agent filter.

<p align="center">
  <img src="docs/images/panel.png" width="760" alt="The panel in light and dark mode: three status tiles, a Claude / Codex filter, and sessions grouped by Needs you, Unread and Running">
</p>

In the panel you can:

- click a status tile to show only that state
- filter by agent, when more than one has sessions
- clear every unread session with **Mark read**

The panel follows your system appearance and language (English or Chinese).

## Requirements

- macOS 13 or later
- Xcode Command Line Tools (`xcode-select --install`), for `python3` and `swiftc`
- Any of Claude Code (CLI or Desktop), Codex (CLI 0.169+ or app), Antigravity (2.34+), T3 Code, or Orca

## Install

```sh
git clone https://github.com/Handsomemikezzz/agent-monitor.git ~/agent-status
~/agent-status/install.sh
```

The install script:

1. Adds hooks to `~/.codex/hooks.json` and `~/.gemini/config/hooks.json`. It backs up each file first and leaves other hooks alone. Claude Code needs no hooks; hooks that older versions added to `~/.claude/settings.json` are removed.
2. Builds the app into `build/Agent Status.app` and starts it at login with a LaunchAgent.
3. Asks you to trust the hooks in Codex. Codex only runs hooks you've trusted.

If you skipped step 3, run this later, or use **Settings → Hooks → Review hooks** in the Codex app:

```sh
~/agent-status/bin/agent-status trust-codex
```

Antigravity reads its hooks when its background agent process starts. After installing, quit Antigravity with ⌘Q; if `agy --hub` processes are still running, end them (or log out and back in) before reopening it.

To uninstall:

```sh
~/agent-status/uninstall.sh
```

## How it works

1. Codex and Antigravity call `bin/agent-status hook` on their events. It writes one JSON file per session to `~/.agent-status/`.
2. The app watches that folder and updates as soon as a file changes.
3. Claude Code keeps its live state in its session registry (`~/.claude/sessions/<pid>.json`). The app watches it for running, waiting and finished turns. Claude Code needs no hooks. A terminal session jumps back to the app its process runs in (iTerm, Terminal, VS Code…).
4. Agent Status reads Orca's running local app over its Unix socket and watches the chat and terminal SQLite logs for changes. Orca needs no Agent Status hooks. Sessions managed by Orca or T3 Code appear under their respective apps.
5. Some changes don't fire a hook, such as pressing Esc in Claude Code. To catch these, the app also checks transcripts and the apps' own session records when you open the panel, and every 30 seconds while the badge shows any session. When nothing is shown, it does no periodic work. Each check takes about 0.2 seconds of CPU (~0.2–0.24s wall time).

| Event | Claude Code | Codex | Antigravity | Orca | State |
|---|---|---|---|---|---|
| Working | registry `busy` | `UserPromptSubmit` | `PreInvocation` | `working` | 🟢 Running |
| Approval or question | registry `waiting` (plan / question from the transcript) | `PermissionRequest` | `PreToolUse` (ask tools), transcript | `blocked` or `waiting` | 🟡 Needs you |
| Turn finished | registry `idle` + transcript | `Stop` | `Stop` | `done` + unread mark | 🔵 Unread |
| Interrupted or closed | transcript | `Interrupt` | transcript | `interrupted` or closed | hidden |

Session states have no timeouts. A session keeps its state until the session itself changes, so a long task stays **Running** and an unread result stays **Unread**. An unread session clears when you open it in the panel or in the app, or send it a new message. If the Claude or Codex app quits during a turn, that turn ends. A terminal session ends when its process is gone, even if it never sent its end hook.

A finish counts as unread only if Agent Status saw that turn running, or the app itself marks it unread (Claude Desktop, the Codex app, and Orca). Reopening an old chat doesn't bring it back as unread. When the app marks a chat unread, including **Mark as unread** by hand, it shows here too, however old the chat is.

The standalone adapters skip subagents and the Codex app's internal background sessions. Orca follows its own agent list.

See [DESIGN.md](DESIGN.md) (in Chinese) for the full design.

## Privacy

Everything stays on your Mac. Agent Status reads the agents' files and queries Orca over a local Unix socket. It writes to:

- `~/.agent-status/`
- its LaunchAgent
- the hook entries in the Codex and Antigravity files above (and, once, removing old ones from `~/.claude/settings.json`)
- Codex's trust record for those hooks, after you agree

## Commands

```sh
bin/agent-status status        # sessions shown in the panel, as JSON
bin/agent-status seen-all      # mark all finished sessions as seen
bin/agent-status trust-codex   # trust the hooks in Codex
bin/agent-status uninstall     # remove the hooks and the app
python3 tests/test_states.py   # run the tests
```

To log every hook event to `~/.agent-status/debug.log`, run `touch ~/.agent-status/.debug`. Delete that file to stop.

## Limitations

- Jumping back uses deep links that Claude and Codex don't document. If a link stops working, clicking still brings the app to the front. Antigravity has no link to a single conversation, so clicking brings Antigravity to the front.
- Orca jumps to existing local chats and live terminal panes. For a sleeping pane, a remote workspace or an unavailable target, the click brings the running Orca app to the front. The local runtime and database formats can change with Orca updates.
- Antigravity support is experimental: running and finished are tested with real sessions; "needs you" is built from its documentation and hasn't been seen in a real session yet.
- Changes that don't fire a hook, like an Antigravity interruption, can take up to 30 seconds to show.
- Agent Status can tell when a terminal session's process is gone for Claude Code and Codex, not yet for the Antigravity CLI.
- Transcripts, Claude Desktop's session files and unread marks, Claude Code's session registry, Codex's database and Antigravity's records are internal formats and may change. For Codex and Antigravity the hooks still work if they can't be read; for Claude Code the registry is the only source.
- The app is built and signed on your Mac by `install.sh`. There's no prebuilt download.
