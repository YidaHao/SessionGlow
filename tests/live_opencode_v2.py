"""Local v2 shell/form lifecycle with synthetic sessions; no model requests."""

import argparse
import base64
import json
import os
from pathlib import Path
import queue
import re
import secrets
import socket
import subprocess
import threading
import time
import urllib.parse
import urllib.request


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default=str(Path.home() / ".opencode/bin/opencode"))
    parser.add_argument("--server", help="Existing local v2 server URL; credentials via environment")
    args = parser.parse_args()
    process = None
    sessions = []
    password = os.environ.get("OPENCODE_SERVER_PASSWORD", "") if args.server else secrets.token_urlsafe(24)
    login = os.environ.get("OPENCODE_SERVER_USERNAME", "opencode") + ":" + password
    headers = {"Authorization": "Basic " + base64.b64encode(login.encode()).decode(), "Content-Type": "application/json"}
    base = args.server

    def api(path, method="GET", body=None):
        request = urllib.request.Request(base + "/api" + path, method=method, headers=headers,
                                         data=json.dumps(body).encode() if body is not None else None)
        with urllib.request.urlopen(request, timeout=15) as response:
            raw = response.read()
            return json.loads(raw) if raw else None

    def health():
        with urllib.request.urlopen("http://127.0.0.1:8790/health", timeout=3) as response:
            return json.load(response)

    def wait_state(sid, state):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            found = next((r for r in health()["sessions"] if r["id"] == sid), None)
            if found and found["state"] == state:
                return found
            time.sleep(0.1)
        raise AssertionError(f"v2 test session did not reach {state}")

    try:
        if not base:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            env = dict(os.environ, OPENCODE_SERVER_PASSWORD=password,
                       OPENCODE_CONFIG_CONTENT=json.dumps({"plugins": [str(ROOT / "plugin/sessionglow.mjs")]}))
            process = subprocess.Popen([args.binary, "serve", "--hostname", "127.0.0.1", "--port", str(port)],
                                       cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            lines = queue.Queue()
            def collect():
                for line in process.stdout:
                    lines.put(line)
            threading.Thread(target=collect, daemon=True).start()
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                try:
                    line = lines.get(timeout=0.25)
                except queue.Empty:
                    continue
                match = re.search(r"http://127\.0\.0\.1:\d+", line)
                if match:
                    base = match.group(0)
                    break
            assert base, "Temporary v2 server did not start"
        version = api("/info")["version"]
        print("Testing OpenCode", version, "at", base, flush=True)
        assert version.startswith("2.")
        created = api("/session", "POST", {"title": "SessionGlow v2 integration check", "location": {"directory": str(ROOT)}})["data"]
        sid = created["id"]
        sessions.append(sid)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            listed = api("/plugin?" + urllib.parse.urlencode({"location[directory]": str(ROOT)}))
            matching = [p for p in listed.get("data", []) if p.get("id") == "sessionglow" or "sessionglow" in str(p.get("source"))]
            if any(p.get("state", {}).get("status") == "active" for p in matching):
                print("PASS: SessionGlow v2 plugin is active", flush=True)
                break
            time.sleep(0.2)
        else:
            raise AssertionError("SessionGlow v2 plugin did not become active")
        wait_state(sid, "unknown")
        print("PASS: new empty v2 session appears in the panel", flush=True)
        api(f"/session/{sid}/shell", "POST", {"command": "sleep 3"})
        wait_state(sid, "running")
        wait_state(sid, "done")
        print("PASS: actual v2 shell task -> running -> completed", flush=True)
        form = api(f"/session/{sid}/form", "POST", {"title": "Synthetic review question", "fields": [{"key": "ok", "type": "boolean", "title": "Confirm?"}]})
        form = form.get("data", form)
        wait_state(sid, "waiting")
        api(f"/session/{sid}/form/{form['id']}/reply", "POST", {"answer": {"ok": True}})
        wait_state(sid, "running")
        api(f"/session/{sid}/shell", "POST", {"command": "exit 1"})
        wait_state(sid, "failed")
        print("PASS: v2 form confirmation/reply and nonzero exit failure", flush=True)
    finally:
        for sid in sessions:
            try:
                api(f"/session/{sid}", "DELETE")
            except Exception:
                pass
        if process:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill(); process.wait(timeout=3)
            process.stdout.close()


if __name__ == "__main__":
    main()
