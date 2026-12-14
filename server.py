"""
MCP Windows — let an AI agent drive a Windows PC.

Two modes that complement each other:
  - UI Automation (pywinauto/UIA): reads the real tree of controls and clicks by NAME.
    Precise, fast, unaffected by windows moving. Works with most software.
  - Vision (screenshot + coordinates): the safety net. Works on EVERYTHING, including
    games and canvases that UIA cannot see.

Safeguards (see config.json):
  - FAILSAFE: mouse in the top-left corner of the screen = everything stops.
  - Blocklist: no action at all (no capture, click or keystroke) when the active window
    matches a sensitive pattern (bank, password manager, crypto wallet...).
"""

from __future__ import annotations

import ctypes
import io
import json
import logging
import re
import sys
import time
from pathlib import Path
from typing import Any, Literal

# --- All noise goes to stderr: stdout is reserved for the MCP protocol (stdio) ---
logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                    format="[mcp-windows] %(levelname)s %(message)s")
log = logging.getLogger("mcp-windows")

import warnings
warnings.filterwarnings("ignore")

# --- DPI awareness BEFORE any graphics import, otherwise clicks land off-target
#     on a scaled display (125%, 150%...) ---
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception as exc:  # pragma: no cover
        log.warning("DPI awareness not applied: %s", exc)

import mss
import pyautogui
import pydirectinput
import pygetwindow as gw
from PIL import Image as PILImage

from mcp.server import MCPServer
from mcp.server.mcpserver import Image

pyautogui.FAILSAFE = True     # mouse in the top-left corner => abort
pyautogui.PAUSE = 0.05
pydirectinput.PAUSE = 0.02

ROOT = Path(__file__).parent
CONFIG_PATH = ROOT / "config.json"


def load_config() -> dict[str, Any]:
    with CONFIG_PATH.open(encoding="utf-8") as fh:
        return json.load(fh)


CONFIG = load_config()
BLOCKED = [re.compile(p, re.IGNORECASE) for p in CONFIG["blocked_window_patterns"]]

# Frame of the last capture, to convert coordinates read on the image
# into real screen coordinates.
_last_capture: dict[str, float] = {"scale": 1.0, "origin_x": 0.0, "origin_y": 0.0}


# ----------------------------------------------------------------------------
# Safety
# ----------------------------------------------------------------------------

class Blocked(Exception):
    """Raised when an action targets a protected window."""


def active_window_title() -> str:
    hwnd = ctypes.windll.user32.GetForegroundWindow()
    length = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1)
    ctypes.windll.user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def matched_pattern(title: str) -> str | None:
    for rx in BLOCKED:
        if rx.search(title or ""):
            return rx.pattern
    return None


def guard(target_title: str | None = None) -> None:
    """Refuse to act if the active window — or the targeted one — is protected."""
    for title in (active_window_title(), target_title):
        if title is None:
            continue
        hit = matched_pattern(title)
        if hit:
            raise Blocked(
                f"Action refused: the window \"{title}\" matches the protected pattern "
                f"\"{hit}\". Edit config.json to lift the protection."
            )


# ----------------------------------------------------------------------------
# Windows
# ----------------------------------------------------------------------------

def _windows() -> list[Any]:
    out = []
    for w in gw.getAllWindows():
        try:
            if w.title and w.visible and w.width > 0 and w.height > 0:
                out.append(w)
        except Exception:
            continue
    return out


def find_window(title: str) -> Any:
    """Find a window by partial, case-insensitive title match."""
    needle = title.lower()
    wins = _windows()
    for w in wins:
        if w.title.lower() == needle:
            return w
    for w in wins:
        if needle in w.title.lower():
            return w
    raise ValueError(
        f"No window matches \"{title}\". "
        f"Open: {[w.title for w in wins][:20]}"
    )


# ----------------------------------------------------------------------------
# Server
# ----------------------------------------------------------------------------

server = MCPServer(
    name="windows",
    instructions=(
        "Drives the user's Windows PC.\n\n"
        "RECOMMENDED METHOD — always try UI Automation first:\n"
        "  1. list_windows() to see what is open\n"
        "  2. focus_window(title) to bring the target to the front\n"
        "  3. read_ui(title) to read the real controls, then click_element(name)\n"
        "     or set_element_text(name, text). It is precise and does not miss.\n\n"
        "VISION FALLBACK — when read_ui sees nothing (games, canvases, old software):\n"
        "  screenshot() then click(x, y), reading the coordinates on the image.\n"
        "  click() coordinates default to those of the LAST capture.\n\n"
        "GAMES — DirectX engines ignore pyautogui. Use game_key(),\n"
        "  game_click() and game_move_mouse(), which go through SendInput.\n"
        "  NEVER target an online game with anti-cheat: the account gets banned.\n\n"
        "BEFORE ANY IRREVERSIBLE ACTION (send, pay, delete, confirm):\n"
        "  show the user a screenshot and wait for their explicit approval."
    ),
)


# ----------------------------------------------------------------------------
# Vision
# ----------------------------------------------------------------------------

@server.tool()
def screenshot(window_title: str | None = None, full_quality: bool = False) -> Image:
    """Capture the screen, or one window if window_title is given.

    The image is downscaled to stay readable without flooding the context. Coordinates
    read on this image can be passed straight to click() / move_mouse() / drag()
    (they convert them back to screen coordinates).

    Args:
        window_title: partial title of the window to capture. None = whole screen.
        full_quality: True for a full-size PNG capture (small text, details).
    """
    guard(window_title)

    if window_title:
        w = find_window(window_title)
        region = {"left": w.left, "top": w.top, "width": w.width, "height": w.height}
        origin = (float(w.left), float(w.top))
    else:
        region = None
        origin = (0.0, 0.0)

    with mss.mss() as sct:
        mon = region or sct.monitors[1]
        raw = sct.grab(mon)
        img = PILImage.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        if region is None:
            origin = (float(mon["left"]), float(mon["top"]))

    scale = 1.0
    max_w = CONFIG["max_image_width"]
    if not full_quality and img.width > max_w:
        scale = max_w / img.width
        img = img.resize((max_w, int(img.height * scale)), PILImage.LANCZOS)

    _last_capture.update(scale=scale, origin_x=origin[0], origin_y=origin[1])

    buf = io.BytesIO()
    if full_quality:
        img.save(buf, format="PNG")
        return Image(data=buf.getvalue(), format="png")
    img.save(buf, format="JPEG", quality=CONFIG["jpeg_quality"])
    return Image(data=buf.getvalue(), format="jpeg")


def to_screen(x: float, y: float, space: str) -> tuple[int, int]:
    """Convert image coordinates (last capture) into screen coordinates."""
    if space == "screen":
        return int(x), int(y)
    s = _last_capture["scale"] or 1.0
    return (
        int(x / s + _last_capture["origin_x"]),
        int(y / s + _last_capture["origin_y"]),
    )


@server.tool()
def screen_info() -> dict[str, Any]:
    """Screen resolutions, mouse position, active window, safeguard status."""
    with mss.mss() as sct:
        monitors = [dict(m) for m in sct.monitors[1:]]
    pos = pyautogui.position()
    title = active_window_title()
    return {
        "monitors": monitors,
        "mouse": {"x": pos.x, "y": pos.y},
        "active_window": title,
        "active_window_blocked": matched_pattern(title) is not None,
        "last_capture": dict(_last_capture),
    }


# ----------------------------------------------------------------------------
# Windows
# ----------------------------------------------------------------------------

@server.tool()
def list_windows() -> list[dict[str, Any]]:
    """List visible windows: title, position, size, and whether they are protected."""
    active = active_window_title()
    out = []
    for w in _windows():
        out.append({
            "title": w.title,
            "x": w.left, "y": w.top, "width": w.width, "height": w.height,
            "minimized": bool(w.isMinimized),
            "active": w.title == active,
            "blocked": matched_pattern(w.title) is not None,
        })
    return out


@server.tool()
def focus_window(title: str) -> str:
    """Bring a window to the front (partial title match)."""
    guard(title)
    w = find_window(title)
    try:
        if w.isMinimized:
            w.restore()
        w.activate()
    except Exception:
        # pygetwindow sometimes fails depending on the current focus: direct Win32 fallback.
        hwnd = w._hWnd
        ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        ctypes.windll.user32.SetForegroundWindow(hwnd)
    time.sleep(0.25)
    return f"Active window: {w.title}"


# ----------------------------------------------------------------------------
# UI Automation
# ----------------------------------------------------------------------------

def _uia_root(window_title: str | None):
    from pywinauto import Desktop
    desktop = Desktop(backend="uia")
    if window_title is None:
        hwnd = ctypes.windll.user32.GetForegroundWindow()
    else:
        hwnd = find_window(window_title)._hWnd
    return desktop.window(handle=hwnd)


def _walk(root, max_nodes: int, max_depth: int):
    """Bounded breadth-first walk. UIA trees (Chrome, Electron) can be huge:
    without a bound, the call never returns."""
    nodes: list[dict[str, Any]] = []
    queue: list[tuple[Any, int, str]] = [(root, 0, "")]
    while queue and len(nodes) < max_nodes:
        elem, depth, parent = queue.pop(0)
        try:
            info = elem.element_info
            name = (info.name or "").strip()
            ctrl = info.control_type or ""
            rect = info.rectangle
        except Exception:
            continue

        if name or ctrl in ("Button", "Edit", "CheckBox", "ComboBox", "MenuItem", "Tab"):
            nodes.append({
                "name": name,
                "type": ctrl,
                "depth": depth,
                "parent": parent,
                "center": [(rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2],
                "rect": [rect.left, rect.top, rect.right, rect.bottom],
                "enabled": bool(getattr(info, "enabled", True)),
            })

        if depth < max_depth:
            try:
                for child in elem.children():
                    queue.append((child, depth + 1, name or parent))
            except Exception:
                continue
    return nodes


@server.tool()
def read_ui(window_title: str | None = None, filter_text: str | None = None) -> dict[str, Any]:
    """Read the tree of real controls of a window (buttons, fields, menus, lists).

    Prefer this over screenshot+click: you get the real names and positions, so no
    blind clicking. Returns an empty list on surfaces UIA does not describe (games,
    canvases) — switch to vision in that case.

    Args:
        window_title: partial title. None = active window.
        filter_text: only keep controls whose name contains this text.
    """
    guard(window_title)
    try:
        root = _uia_root(window_title)
        nodes = _walk(root, CONFIG["ui_max_nodes"], CONFIG["ui_max_depth"])
    except Exception as exc:
        return {"error": f"UIA unavailable on this window: {exc}",
                "hint": "Switch to screenshot() + click().", "elements": []}

    if filter_text:
        needle = filter_text.lower()
        nodes = [n for n in nodes if needle in n["name"].lower()]

    return {
        "window": window_title or active_window_title(),
        "count": len(nodes),
        "truncated": len(nodes) >= CONFIG["ui_max_nodes"],
        "elements": nodes,
    }


def _find_element(window_title: str | None, name: str, control_type: str | None):
    root = _uia_root(window_title)
    nodes = _walk(root, CONFIG["ui_max_nodes"], CONFIG["ui_max_depth"])
    needle = name.lower()
    exact = [n for n in nodes if n["name"].lower() == needle]
    partial = [n for n in nodes if needle in n["name"].lower()]
    for pool in (exact, partial):
        if control_type:
            hit = [n for n in pool if n["type"].lower() == control_type.lower()]
            if hit:
                return hit[0]
        elif pool:
            return pool[0]
    raise ValueError(
        f"No control \"{name}\". Visible: "
        f"{[n['name'] for n in nodes if n['name']][:25]}"
    )


@server.tool()
def click_element(name: str, window_title: str | None = None,
                  control_type: str | None = None, double: bool = False) -> str:
    """Click a control by its NAME rather than by coordinates.

    This is the reliable method: it does not miss if the window moved or was resized.

    Args:
        name: label of the control (exact match, then partial).
        window_title: partial window title. None = active window.
        control_type: to resolve ambiguity (Button, Edit, MenuItem, CheckBox...).
        double: True for a double-click.
    """
    guard(window_title)
    node = _find_element(window_title, name, control_type)
    x, y = node["center"]
    pyautogui.click(x, y, clicks=2 if double else 1)
    return f"Clicked \"{node['name']}\" ({node['type']}) at ({x}, {y})"


@server.tool()
def set_element_text(name: str, text: str, window_title: str | None = None,
                     clear: bool = True) -> str:
    """Type into an input field designated by its name.

    Args:
        name: label of the field.
        text: text to type.
        clear: empty the field before typing.
    """
    guard(window_title)
    node = _find_element(window_title, name, None)
    x, y = node["center"]
    pyautogui.click(x, y)
    time.sleep(0.1)
    if clear:
        pyautogui.hotkey("ctrl", "a")
        pyautogui.press("delete")
    pyautogui.write(text, interval=0.01)
    return f"Typed into \"{node['name']}\": {text[:80]}"


# ----------------------------------------------------------------------------
# Mouse & keyboard (vision mode)
# ----------------------------------------------------------------------------

Space = Literal["image", "screen"]


@server.tool()
def click(x: float, y: float, button: str = "left", clicks: int = 1,
          space: Space = "image") -> str:
    """Click at coordinates.

    Args:
        x, y: coordinates. By default read on the LAST capture; conversion to the
              screen is automatic.
        button: left, right or middle.
        clicks: 1 = single, 2 = double.
        space: "image" (coords of the last screenshot) or "screen" (absolute coords).
    """
    guard()
    sx, sy = to_screen(x, y, space)
    pyautogui.click(sx, sy, clicks=clicks, button=button)
    return f"{button} click x{clicks} at ({sx}, {sy}) [screen]"


@server.tool()
def move_mouse(x: float, y: float, space: Space = "image", duration: float = 0.2) -> str:
    """Move the cursor without clicking (useful to trigger a hover)."""
    guard()
    sx, sy = to_screen(x, y, space)
    pyautogui.moveTo(sx, sy, duration=duration)
    return f"Cursor at ({sx}, {sy})"


@server.tool()
def drag(x1: float, y1: float, x2: float, y2: float,
         space: Space = "image", duration: float = 0.4) -> str:
    """Drag and drop from one point to another."""
    guard()
    ax, ay = to_screen(x1, y1, space)
    bx, by = to_screen(x2, y2, space)
    pyautogui.moveTo(ax, ay)
    pyautogui.dragTo(bx, by, duration=duration, button="left")
    return f"Dragged ({ax}, {ay}) -> ({bx}, {by})"


@server.tool()
def type_text(text: str, interval: float = 0.01) -> str:
    """Type text on the keyboard into the active window."""
    guard()
    pyautogui.write(text, interval=interval)
    return f"Typed: {text[:120]}"


@server.tool()
def press_key(keys: str, presses: int = 1) -> str:
    """Press a key or a combination.

    Args:
        keys: "enter", "escape", "f5", "tab", or a shortcut "ctrl+s", "alt+tab",
              "ctrl+shift+n".
        presses: number of repetitions.
    """
    guard()
    parts = [k.strip().lower() for k in keys.split("+")]
    for _ in range(presses):
        if len(parts) > 1:
            pyautogui.hotkey(*parts)
        else:
            pyautogui.press(parts[0])
    return f"Key \"{keys}\" x{presses}"


@server.tool()
def scroll(amount: int, x: float | None = None, y: float | None = None,
           space: Space = "image") -> str:
    """Scroll. Positive amount = up, negative = down."""
    guard()
    if x is not None and y is not None:
        sx, sy = to_screen(x, y, space)
        pyautogui.moveTo(sx, sy)
    pyautogui.scroll(amount)
    return f"Scrolled {amount}"


# ----------------------------------------------------------------------------
# Games (SendInput — DirectX engines ignore pyautogui)
# ----------------------------------------------------------------------------

@server.tool()
def game_key(key: str, duration: float = 0.0) -> str:
    """A key press that DirectX games register (goes through SendInput).

    Args:
        key: "w", "space", "shift", "e"...
        duration: hold time in seconds. 0 = short press.
    """
    guard()
    k = key.strip().lower()
    if duration > 0:
        pydirectinput.keyDown(k)
        time.sleep(min(duration, 10.0))
        pydirectinput.keyUp(k)
        return f"Key \"{k}\" held {duration}s"
    pydirectinput.press(k)
    return f"Key \"{k}\" (game)"


@server.tool()
def game_click(button: str = "left", duration: float = 0.0) -> str:
    """A click that DirectX games register. duration > 0 to hold it (charged attack)."""
    guard()
    if duration > 0:
        pydirectinput.mouseDown(button=button)
        time.sleep(min(duration, 10.0))
        pydirectinput.mouseUp(button=button)
        return f"{button} click held {duration}s"
    pydirectinput.click(button=button)
    return f"{button} click (game)"


@server.tool()
def game_move_mouse(dx: int, dy: int) -> str:
    """RELATIVE mouse movement — this is how you turn the camera in a game.

    Positive dx = right, positive dy = down.
    """
    guard()
    pydirectinput.moveRel(dx, dy, relative=True)
    return f"Camera moved by ({dx}, {dy})"


# ----------------------------------------------------------------------------
# Safeguards
# ----------------------------------------------------------------------------

@server.tool()
def guard_status() -> dict[str, Any]:
    """Safeguard status: blocked patterns and active window."""
    title = active_window_title()
    return {
        "failsafe": "Mouse in the top-left corner of the screen = immediate stop.",
        "blocked_patterns": CONFIG["blocked_window_patterns"],
        "config_file": str(CONFIG_PATH),
        "active_window": title,
        "active_window_blocked": matched_pattern(title) is not None,
    }


@server.tool()
def reload_config() -> str:
    """Reload config.json without restarting the server (after editing the blocklist)."""
    global CONFIG, BLOCKED
    CONFIG = load_config()
    BLOCKED = [re.compile(p, re.IGNORECASE) for p in CONFIG["blocked_window_patterns"]]
    return f"Config reloaded: {len(BLOCKED)} protected patterns."


if __name__ == "__main__":
    log.info("MCP Windows started — %d protected patterns", len(BLOCKED))
    server.run()
