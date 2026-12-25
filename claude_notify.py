#!/usr/bin/python3
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import gi

gi.require_version("Notify", "0.7")
from gi.repository import GLib, Notify

ICON = Path.home() / ".claude" / "claude-icon.png"
REPLY_MAX_CHARS = 120

# GNOME keeps clicked-away notifications in the tray, and a click there only works while this process lives
MAX_WAIT_SECONDS = 3600

URGENCIES = {
    "low": Notify.Urgency.LOW,
    "normal": Notify.Urgency.NORMAL,
    "critical": Notify.Urgency.CRITICAL,
}


@dataclass
class PaneLocation:
    tab_number: int
    is_visible: bool


def wezterm_json(*args: str) -> Any:
    result = subprocess.run(["wezterm", "cli", *args, "--format", "json"], capture_output=True, text=True, check=True)
    return json.loads(result.stdout)


def pane_location(pane_id: int) -> PaneLocation | None:
    panes = wezterm_json("list")
    clients = wezterm_json("list-clients")
    tab_of_pane = {pane["pane_id"]: pane["tab_id"] for pane in panes}

    mine = next((pane for pane in panes if pane["pane_id"] == pane_id), None)
    if mine is None:
        return None

    focused_tab = tab_of_pane.get(clients[0]["focused_pane_id"]) if len(clients) > 0 else None

    # tab_id is a stable id, not the visible index, so derive the index from display order
    tab_ids = list(dict.fromkeys(pane["tab_id"] for pane in panes if pane["window_id"] == mine["window_id"]))
    return PaneLocation(tab_number=tab_ids.index(mine["tab_id"]) + 1, is_visible=mine["tab_id"] == focused_tab)


def last_reply(transcript_path: Path) -> str | None:
    for line in reversed(transcript_path.read_text().splitlines()):
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if entry.get("type") != "assistant":
            continue

        content = entry.get("message", {}).get("content")
        if not isinstance(content, list):
            continue
        texts = [item["text"] for item in content if item.get("type") == "text"]
        if len(texts) > 0:
            return texts[0].splitlines()[0][:REPLY_MAX_CHARS] if len(texts[0]) > 0 else None
    return None


def notification_body(hook_input: dict[str, Any]) -> str:
    message = hook_input.get("message")
    if message is not None:
        return f"Input needed: {message}"

    transcript = hook_input.get("transcript_path")
    reply = None
    if transcript is not None and Path(transcript).is_file():
        reply = last_reply(Path(transcript))
    return f"Reply: {reply if reply is not None else 'Task finished ✅'}"


def focus_pane(pane_id: int) -> None:
    subprocess.run(["wezterm", "cli", "activate-pane", "--pane-id", str(pane_id)], check=False)
    subprocess.run(["xdotool", "search", "--class", "org.wezfurlong.wezterm", "windowactivate"], check=False)


def show_and_wait(title: str, body: str, urgency: str, pane_id: int | None) -> None:
    Notify.init("Claude Code")
    loop = GLib.MainLoop()

    notification = Notify.Notification.new(title, body, str(ICON))
    notification.set_urgency(URGENCIES[urgency])
    if pane_id is not None:
        notification.add_action("default", "Open tab", lambda *_: focus_pane(pane_id))
    notification.connect("closed", lambda *_: loop.quit())
    notification.show()

    GLib.timeout_add_seconds(MAX_WAIT_SECONDS, loop.quit)
    loop.run()


def detach() -> None:
    if os.fork() > 0:
        sys.exit(0)
    os.setsid()

    devnull = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(devnull, fd)


def main() -> None:
    urgency = sys.argv[1] if len(sys.argv) > 1 else "normal"
    if urgency not in URGENCIES:
        sys.exit(f"Unknown urgency {urgency!r}, expected one of {', '.join(URGENCIES)}")
    hook_input = json.load(sys.stdin)

    pane_env = os.environ.get("WEZTERM_PANE")
    pane_id = int(pane_env) if pane_env is not None else None
    location = pane_location(pane_id) if pane_id is not None else None
    if location is not None and location.is_visible:
        return

    title = f"Claude Code · {hook_input['cwd']}"
    if location is not None:
        title = f"[Tab {location.tab_number}] {title}"
    body = notification_body(hook_input)

    # The hook waits for this process, so the click handler lives on in a detached child
    detach()
    show_and_wait(title=title, body=body, urgency=urgency, pane_id=pane_id)


if __name__ == "__main__":
    main()
