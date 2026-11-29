#!/usr/bin/env python3
"""Duo Studio bridge between Claude Code and your Telegram (the panel bot). Python 3.9+, standard library only.

  * Claude tells you when it has finished (Stop hook) or waits for you (Notification hook).
  * Claude asks you in Telegram and waits for the answer (MCP tool telegram_ask; telegram_notify for messages).
  * You give tasks to a project from Telegram: /projects, /task <project> <text>, or reply to a message of Claude.
    A session started with `claude-tg` gets them at once (Claude Code channel) and tool permissions can be
    allowed / denied from Telegram; a plain `claude` session gets them when it finishes its current work.

Set up (key: panel → Settings → API keys, access "Claude Code ⇄ Telegram"; Telegram linked in Settings):
    python3 studio-cc.py install --url https://studio.k2drive.com --key duo_…
Then in any project:  claude-tg   (or plain claude).  Project name = git folder name, or STUDIO_CC_PROJECT.
Other commands: test, uninstall, mcp / hook (run by Claude Code).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

NAME = "studio-tg"  # MCP server name in Claude Code
HOME = Path.home()
CONFIG = HOME / ".config" / "studio-cc" / "config.json"
STATE = HOME / ".cache" / "studio-cc"
INSTALL_DIR = HOME / ".studio-cc"
SETTINGS = HOME / ".claude" / "settings.json"
WAIT = 25  # long poll seconds (the server allows up to 25)
CHANNEL = os.environ.get("STUDIO_CC_CHANNEL") == "1"  # set by claude-tg
MIN_SECONDS = float(os.environ.get("STUDIO_CC_MIN_SECONDS", "") or 0)  # notify "finished" only after turns this long


# ===== Config and HTTP =====
def config() -> dict:
    conf = {}
    try:
        conf = json.loads(CONFIG.read_text())
    except (OSError, ValueError):
        pass
    conf["url"] = os.environ.get("STUDIO_URL") or conf.get("url") or ""
    conf["key"] = os.environ.get("STUDIO_KEY") or conf.get("key") or ""
    conf.setdefault("min_seconds", 30)
    return conf


def request(method: str, path: str, body=None, query=None, timeout=20):
    conf = config()
    if not conf["url"] or not conf["key"]:
        raise RuntimeError(f"Not set up: run `studio-cc.py install --url … --key …` ({CONFIG})")
    url = conf["url"].rstrip("/") + "/api/team/code" + path + ("?" + urllib.parse.urlencode(query) if query else "")
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {conf['key']}", "Content-Type": "application/json", "User-Agent": "studio-cc"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        detail = e.read()[:300].decode(errors="replace")
        try:
            detail = json.loads(detail).get("detail", detail)
        except ValueError:
            pass
        raise RuntimeError(f"Studio {e.code}: {detail}") from None


def project_name(cwd: str | None = None) -> str:
    if os.environ.get("STUDIO_CC_PROJECT"):
        return os.environ["STUDIO_CC_PROJECT"]
    cwd = cwd or os.getcwd()
    try:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=cwd, capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        top = ""
    return Path(top or cwd).name or "project"


HOST = socket.gethostname().split(".")[0][:60]


def send(project: str, text: str, kind: str = "notify", options=None) -> dict:
    return request("POST", "/messages", {"project": project, "host": HOST, "kind": kind, "text": text, "options": options or []})


def wait_answer(message_id: int, minutes: float, stop: threading.Event | None = None) -> str | None:
    end = time.time() + minutes * 60
    while time.time() < end and not (stop and stop.is_set()):
        try:
            m = request("GET", f"/messages/{message_id}", query={"wait": WAIT}, timeout=WAIT + 15)
        except (RuntimeError, OSError):
            time.sleep(5)
            continue
        if m["status"] != "pending":
            return m["answer"] if m["status"] == "answered" else None
    try:
        request("POST", f"/messages/{message_id}/expire")
    except (RuntimeError, OSError):
        pass
    return None


def remote_marker(project: str) -> Path:
    return STATE / f"remote-{''.join(c if c.isalnum() else '_' for c in project)}"


# ===== MCP server (stdio) with the Claude Code channel =====
INSTRUCTIONS = """Bridge to the user's Telegram (Duo Studio panel bot).
- telegram_notify: send the user a short message (progress, result, a link).
- telegram_ask: ask the user and wait for the answer — use it instead of asking in the terminal when the user is away
  (they started you with claude-tg, or the work came from Telegram), e.g. to choose between options or confirm something risky.
Messages that arrive as <channel source="studio-tg" …> are tasks the user sent from Telegram: treat them like a prompt from the
user, do the work, and when done send the result with telegram_notify (a short summary)."""

TOOLS = [
    {"name": "telegram_notify", "description": "Send the user a message in Telegram (they may be away from the terminal).",
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
    {"name": "telegram_ask", "description": "Ask the user a question in Telegram and wait for the answer (buttons for options, or a free-text reply). "
                                            "Returns the answer, or says nobody answered in time.",
     "inputSchema": {"type": "object", "properties": {
         "question": {"type": "string"},
         "options": {"type": "array", "items": {"type": "string"}, "description": "Short answers shown as buttons (max 8); the user may also reply with text"},
         "timeout_minutes": {"type": "number", "description": "How long to wait (default 30)"}}, "required": ["question"]}},
]


class Server:
    def __init__(self):
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.project = project_name()

    def write(self, msg: dict) -> None:
        with self.lock:
            sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
            sys.stdout.flush()

    def notify_claude(self, method: str, params: dict) -> None:
        self.write({"jsonrpc": "2.0", "method": method, "params": params})

    # --- tools ---
    def call_tool(self, name: str, args: dict) -> str:
        if name == "telegram_notify":
            send(self.project, args["text"])
            return "Sent."
        if name == "telegram_ask":
            minutes = float(args.get("timeout_minutes") or 30)
            m = send(self.project, args["question"], "ask", args.get("options"))
            answer = wait_answer(m["id"], minutes, self.stop)
            return f"The user answered: {answer}" if answer is not None else f"No answer in Telegram within {minutes:g} minutes."
        raise ValueError(f"unknown tool {name}")

    def tool_thread(self, mid, name: str, args: dict) -> None:
        try:
            result = {"content": [{"type": "text", "text": self.call_tool(name, args)}]}
        except Exception as e:  # noqa: BLE001 - tell Claude what went wrong
            result = {"content": [{"type": "text", "text": f"Error: {e}"}], "isError": True}
        self.write({"jsonrpc": "2.0", "id": mid, "result": result})

    # --- channel: tasks from Telegram and permission relay ---
    def poll_tasks(self) -> None:
        while not self.stop.is_set():
            try:
                tasks = request("GET", "/tasks", query={"project": self.project, "host": HOST, "listening": "true", "wait": WAIT}, timeout=WAIT + 15)
            except (RuntimeError, OSError) as e:
                print(f"studio-cc: {e}", file=sys.stderr)
                self.stop.wait(15)
                continue
            for t in tasks:
                STATE.mkdir(parents=True, exist_ok=True)
                remote_marker(self.project).write_text(str(time.time()))
                self.notify_claude("notifications/claude/channel", {"content": t["text"], "meta": {"task_id": str(t["id"]), "via": "telegram"}})

    def permission(self, p: dict) -> None:
        preview = (p.get("input_preview") or "").strip()
        text = f"{p.get('tool_name', '?')}: {p.get('description', '')}" + (f"\n\n{preview[:1500]}" if preview else "")
        try:
            m = send(self.project, text, "permission")
        except (RuntimeError, OSError) as e:
            print(f"studio-cc: {e}", file=sys.stderr)
            return
        answer = wait_answer(m["id"], 60, self.stop)
        if answer in ("allow", "deny"):
            self.notify_claude("notifications/claude/channel/permission", {"request_id": p["request_id"], "behavior": answer})

    # --- JSON-RPC ---
    def handle(self, msg: dict) -> None:
        method, mid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
        if method == "notifications/claude/channel/permission_request":
            threading.Thread(target=self.permission, args=(params,), daemon=True).start()
            return
        if mid is None:
            return
        if method == "initialize":
            caps = {"tools": {}}
            if CHANNEL:
                caps["experimental"] = {"claude/channel": {}, "claude/channel/permission": {}}
            self.write({"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": params.get("protocolVersion") or "2025-06-18", "capabilities": caps,
                "serverInfo": {"name": NAME, "version": "1.0"}, "instructions": INSTRUCTIONS}})
            if CHANNEL:
                threading.Thread(target=self.poll_tasks, daemon=True).start()
        elif method == "tools/list":
            self.write({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}})
        elif method == "tools/call":
            threading.Thread(target=self.tool_thread, args=(mid, params.get("name"), params.get("arguments") or {}), daemon=True).start()
        elif method == "ping":
            self.write({"jsonrpc": "2.0", "id": mid, "result": {}})
        else:
            self.write({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"unknown method {method}"}})

    def run(self) -> None:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                self.handle(json.loads(line))
            except ValueError:
                continue
        self.stop.set()
        if CHANNEL:
            try:
                request("POST", f"/projects/{urllib.parse.quote(self.project, safe='')}/leave", timeout=5)
            except (RuntimeError, OSError):
                pass


# ===== Hooks =====
def last_text(data: dict) -> str:
    if data.get("last_assistant_message"):
        return str(data["last_assistant_message"])
    try:  # older Claude Code: read the transcript
        for line in reversed(Path(data["transcript_path"]).read_text(encoding="utf-8").splitlines()):
            entry = json.loads(line)
            if entry.get("type") == "assistant":
                parts = [c.get("text", "") for c in entry.get("message", {}).get("content", []) if c.get("type") == "text"]
                if any(parts):
                    return "\n".join(parts)
    except (OSError, KeyError, ValueError, TypeError):
        pass
    return ""


def hook() -> None:
    data = json.loads(sys.stdin.read() or "{}")
    event = data.get("hook_event_name")
    project = project_name(data.get("cwd"))
    STATE.mkdir(parents=True, exist_ok=True)
    started = STATE / f"turn-{data.get('session_id', 'x')}"
    if event == "UserPromptSubmit":
        started.write_text(str(time.time()))
        return
    if event == "Notification":
        kind = data.get("notification_type", "")
        if kind == "permission_prompt" and CHANNEL:
            return  # the channel sends it with Allow / Deny buttons
        if kind in ("permission_prompt", "elicitation_dialog", ""):
            send(project, f"⏳ {data.get('message') or 'Claude is waiting for you'}")
        return
    if event != "Stop":
        return
    # New tasks from Telegram: keep working instead of stopping
    tasks = request("GET", "/tasks", query={"project": project, "host": HOST}, timeout=15)
    if tasks:
        remote_marker(project).write_text(str(time.time()))
        listing = "\n".join(f"{i}. {t['text']}" for i, t in enumerate(tasks, 1))
        print(json.dumps({"decision": "block", "reason": f"New task(s) from the user's Telegram for this project:\n{listing}\n"
                          "Do them now; when done, send a short result with the telegram_notify tool."}, ensure_ascii=False))
        return
    try:
        took = time.time() - float(started.read_text())
    except (OSError, ValueError):
        took = 0.0
    remote = remote_marker(project).exists()
    if remote:
        remote_marker(project).unlink(missing_ok=True)
    limit = MIN_SECONDS or float(config().get("min_seconds", 30))
    if remote or took >= limit:
        text = last_text(data).strip()
        send(project, "✅ " + (text[:3000] if text else "Done"))


# ===== Install =====
def _cmd(*args: str) -> str:
    q = (lambda s: f'"{s}"') if os.name == "nt" else (lambda s: "'" + s.replace("'", "'\\''") + "'")
    return " ".join(q(a) for a in args)


def install(url: str, key: str, min_seconds: int) -> None:
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps({"url": url.rstrip("/"), "key": key, "min_seconds": min_seconds}, indent=2))
    try:
        os.chmod(CONFIG, 0o600)
    except OSError:
        pass
    INSTALL_DIR.mkdir(parents=True, exist_ok=True)
    script = INSTALL_DIR / "studio-cc.py"
    if Path(__file__).resolve() != script.resolve():
        shutil.copyfile(__file__, script)
    py = sys.executable or "python3"
    hook_cmd = _cmd(py, str(script), "hook")

    # Hooks in ~/.claude/settings.json (ours replaced, others kept)
    settings = {}
    if SETTINGS.exists():
        settings = json.loads(SETTINGS.read_text() or "{}")
        shutil.copyfile(SETTINGS, SETTINGS.with_suffix(".json.bak-studio-cc"))
    hooks = settings.setdefault("hooks", {})
    for event, extra in (("Stop", {}), ("UserPromptSubmit", {}), ("Notification", {})):
        groups = [g for g in hooks.get(event, []) if not any("studio-cc" in h.get("command", "") for h in g.get("hooks", []))]
        groups.append({**extra, "hooks": [{"type": "command", "command": hook_cmd, "timeout": 30}]})
        hooks[event] = groups
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n")

    # MCP server for every project
    claude = shutil.which("claude")
    if claude:
        subprocess.run([claude, "mcp", "remove", "-s", "user", NAME], capture_output=True)
        subprocess.run([claude, "mcp", "add", "-s", "user", NAME, "--", py, str(script), "mcp"], check=True)
    else:
        print(f"! claude not found on PATH; add the MCP server later: claude mcp add -s user {NAME} -- {py} {script} mcp")

    # claude-tg: Claude Code with the channel (tasks and permissions from Telegram)
    flag = f"--dangerously-load-development-channels server:{NAME}"
    if os.name == "nt":
        wrapper = INSTALL_DIR / "claude-tg.cmd"
        wrapper.write_text(f"@echo off\r\nset STUDIO_CC_CHANNEL=1\r\nclaude {flag} %*\r\n")
    else:
        wrapper = INSTALL_DIR / "claude-tg"
        wrapper.write_text(f'#!/bin/sh\nexport STUDIO_CC_CHANNEL=1\nexec claude {flag} "$@"\n')
        wrapper.chmod(0o755)
        local_bin = HOME / ".local" / "bin"
        if local_bin.is_dir():
            link = local_bin / "claude-tg"
            link.unlink(missing_ok=True)
            link.symlink_to(wrapper)
            wrapper = link
    print(f"✓ config {CONFIG}\n✓ hooks in {SETTINGS}\n✓ MCP server {NAME}\n✓ {wrapper}")
    if not shutil.which("claude-tg"):
        print(f"  add {wrapper.parent} to PATH to run claude-tg from anywhere")
    test()


def uninstall() -> None:
    if SETTINGS.exists():
        settings = json.loads(SETTINGS.read_text() or "{}")
        for event, groups in list(settings.get("hooks", {}).items()):
            groups = [g for g in groups if not any("studio-cc" in h.get("command", "") for h in g.get("hooks", []))]
            if groups:
                settings["hooks"][event] = groups
            else:
                del settings["hooks"][event]
        SETTINGS.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n")
    if shutil.which("claude"):
        subprocess.run(["claude", "mcp", "remove", "-s", "user", NAME], capture_output=True)
    for p in (HOME / ".local" / "bin" / "claude-tg", INSTALL_DIR / "claude-tg", INSTALL_DIR / "claude-tg.cmd"):
        if p.is_symlink() or p.exists():
            p.unlink()
    print(f"Removed hooks, MCP server and claude-tg. Config left in {CONFIG}.")


def test() -> None:
    send(project_name(), f"👋 Bridge works. Project: {project_name()}. Reply to this message to give Claude a task here.")
    print("✓ test message sent to Telegram")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("install")
    i.add_argument("--url", required=True, help="Panel address, e.g. https://studio.k2drive.com")
    i.add_argument("--key", required=True, help="API key duo_… with access Claude Code ⇄ Telegram")
    i.add_argument("--min-seconds", type=int, default=30, help="Say 'finished' only after turns at least this long (default 30)")
    for name in ("uninstall", "test", "mcp", "hook"):
        sub.add_parser(name)
    a = ap.parse_args()
    try:
        if a.cmd == "install":
            install(a.url, a.key, a.min_seconds)
        elif a.cmd == "uninstall":
            uninstall()
        elif a.cmd == "test":
            test()
        elif a.cmd == "mcp":
            Server().run()
        elif a.cmd == "hook":
            hook()
    except Exception as e:  # noqa: BLE001
        print(f"studio-cc: {e}", file=sys.stderr)
        sys.exit(0 if a.cmd == "hook" else 1)  # a broken bridge must not break Claude Code


if __name__ == "__main__":
    main()
