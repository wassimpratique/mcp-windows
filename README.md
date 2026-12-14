# MCP Windows — let an AI agent drive your Windows PC

An [MCP](https://modelcontextprotocol.io) server that gives an agent (Claude Code, or any MCP
client) eyes and hands on Windows: read the screen, click, type, and control almost any application
— **including DirectX games** — with safeguards built in.

## Two modes, and why both

**UI Automation first.** Windows exposes the real tree of controls of every window. The server
reads the actual buttons with their actual names and clicks **by name**: precise, fast, and it does
not miss when a window moves or is resized. Works with most Windows software.

**Vision as the safety net.** Screenshot, then click at coordinates. Less precise, but it works on
what UI Automation cannot describe: games, canvases, old software. Coordinates are read **on the
screenshot itself** — the server remembers the scale and origin of the last capture and converts
them to screen coordinates, even when only one window was captured.

The right method is always: try UI Automation, fall back to vision if it sees nothing. The server
tells the agent exactly that in its instructions.

## Tools

### See
| Tool | |
|---|---|
| `screenshot(window_title?, full_quality?)` | Capture the screen or one window. `full_quality=True` for an unreduced PNG when small text matters. |
| `screen_info()` | Resolution, mouse position, active window, safeguard status. |
| `list_windows()` | Visible windows, with position, size and whether they are protected. |

### Act by name (UI Automation — preferred)
| Tool | |
|---|---|
| `read_ui(window_title?, filter_text?)` | Tree of real controls: name, type, position. |
| `click_element(name, ...)` | Click a control by its label. |
| `set_element_text(name, text, ...)` | Type into a field designated by its name. |
| `focus_window(title)` | Bring a window to the front. |

### Act at coordinates (vision)
| Tool | |
|---|---|
| `click(x, y, button?, clicks?, space?)` | Click. Coordinates default to those of the **last screenshot**. |
| `move_mouse` · `drag` · `scroll` | Move, drag and drop, scroll. |
| `type_text(text)` · `press_key(keys)` | Typing and shortcuts (`ctrl+s`, `alt+tab`). |

### Games
DirectX engines **ignore** `pyautogui` input. These three tools go through `SendInput`, which games
do register.

| Tool | |
|---|---|
| `game_key(key, duration?)` | Key press, optionally held (walk, sprint). |
| `game_click(button?, duration?)` | Click, optionally held (charged attack). |
| `game_move_mouse(dx, dy)` | **Relative** movement — how you turn a game camera. |

⚠️ **Never on an online game with anti-cheat.** Vanguard, EAC and the like detect synthetic input:
that means a permanent ban. Single-player, private co-op and regular software are fine.

### Safeguards
| Tool | |
|---|---|
| `guard_status()` | Blocked patterns and whether the active window is protected. |
| `reload_config()` | Reload `config.json` without restarting. |

## Safeguards

**Failsafe** — move the mouse to the top-left corner of the screen and everything stops at once.
It always works: it is your emergency stop.

**Blocklist** — no action at all, not even a screenshot, while the active window (or the targeted
one) matches a sensitive pattern. Defaults cover banks, PayPal, Revolut, Wise, password managers,
crypto wallets and tax sites. Patterns are regexes tested on the **window title**, so a browser tab
titled "Revolut — Chrome" is blocked too. Edit `config.json`, then call `reload_config()`.
**Add your own bank and any app the agent must never see.**

**Confirmation** — the server instructs the agent to show a screenshot and wait for your explicit
approval before any irreversible action (send, pay, delete, confirm). This is an instruction to
the model, not a technical lock: keep an eye on what it does.

## Install

Windows 10/11, Python 3.10+.

```powershell
git clone https://github.com/wassimpratique/mcp-windows.git
cd mcp-windows
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Register it with your MCP client, for example Claude Code:

```powershell
claude mcp add windows --scope user -- "C:\path\to\mcp-windows\.venv\Scripts\python.exe" "C:\path\to\mcp-windows\server.py"
```

To remove it: `claude mcp remove windows -s user`

## Config

`config.json`:

| Key | |
|---|---|
| `blocked_window_patterns` | Regexes of forbidden windows. |
| `max_image_width` | Maximum capture width (1600). Larger captures are downscaled. |
| `jpeg_quality` | Capture quality (60). |
| `ui_max_nodes` / `ui_max_depth` | Bounds of the UI Automation walk. Without them, a tree like Chrome's never returns. |

## Technical notes

- **DPI awareness** is enabled at start-up. Without it, clicks drift as soon as the display is
  scaled (125 %, 150 %).
- **stdout is reserved for the MCP protocol.** All logs go to stderr — writing to stdout would
  break the connection.

## Security

This server can see your screen and use your mouse and keyboard: whatever the agent decides, it
does, with your permissions. Only connect it to an agent you trust, keep the blocklist up to date,
and stay in front of the screen while it works.

## License

MIT — see [LICENSE](LICENSE).
