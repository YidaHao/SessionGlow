"""X11 end-to-end review test using an isolated app/cache and synthetic sessions."""

import http.client
import json
import os
from pathlib import Path
import select
import subprocess
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]


def main():
    if os.environ.get("XDG_SESSION_TYPE") != "x11":
        raise SystemExit("Run inside an X11 desktop; xdotool is required")
    position = dict(line.split("=", 1) for line in subprocess.check_output(
        ["xdotool", "getmouselocation", "--shell"], text=True).splitlines())
    focus = subprocess.check_output(["xdotool", "getactivewindow"], text=True).strip()
    process = None
    port = None

    def stop():
        nonlocal process
        if process is not None:
            process.terminate()
            process.wait(timeout=5)
            process.stdout.close()
            process = None

    def start(directory):
        nonlocal process, port
        process = subprocess.Popen(["./run.sh", "--port", "0", "--no-plugin-install",
                                    "--config", str(directory / "config.json"), "--cache", str(directory / "sessions.json")],
                                   cwd=ROOT, stdout=subprocess.PIPE, text=True)
        ready, _, _ = select.select([process.stdout], [], [], 8)
        assert ready, "Test panel did not start"
        line = process.stdout.readline().strip()
        assert line.startswith("SessionGlow: http://127.0.0.1:"), line
        port = int(line.rsplit(":", 1)[1])

    def request(method="GET", body=None):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            connection.request(method, "/health" if body is None else "/opencode", json.dumps(body) if body else None)
            response = connection.getresponse()
            raw = response.read()
            assert response.status in (200, 204), response.status
            return json.loads(raw) if raw else None
        finally:
            connection.close()

    def wait_state(state):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            data = request()
            row = next((r for r in data["sessions"] if r["id"] == "review-test"), None)
            if row and row["state"] == state:
                return row
            time.sleep(0.1)
        raise AssertionError(f"Expected {state} in the isolated panel")

    def click(button):
        # Wait for the reviewed row's glide to finish before targeting its new
        # slot; review/unreview changes its group among the synthetic rows.
        time.sleep(0.9)
        rows = request()["sessions"]
        index = next(i for i, row in enumerate(rows) if row["id"] == "review-test")
        deadline = time.monotonic() + 3
        while True:
            search = subprocess.run(["xdotool", "search", "--all", "--onlyvisible", "--pid", str(process.pid),
                                     "--name", "^SessionGlow$"], capture_output=True, text=True, timeout=3)
            if search.returncode == 0:
                result = search.stdout
                break
            assert time.monotonic() < deadline, "Panel was not mapped to the desktop"
            time.sleep(0.05)
        # Qt's tray icon can have the same title/PID. Pick the full-size panel.
        candidates = []
        for wid in result.splitlines():
            geometry = dict(line.split("=", 1) for line in subprocess.check_output(
                ["xdotool", "getwindowgeometry", "--shell", wid], text=True).splitlines())
            candidates.append((int(geometry["WIDTH"]) * int(geometry["HEIGHT"]), wid))
        _, wid = max(candidates)
        subprocess.run(["xdotool", "windowactivate", "--sync", wid, "windowraise", wid], check=True, timeout=3)
        time.sleep(0.1)
        subprocess.run(["xdotool", "mousemove", "--window", wid, "170", str(124 + 91 * index), "click", str(button)],
                       check=True, timeout=3)

    try:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            start(directory)
            row = {"id": "review-test", "title": "SessionGlow · 审阅测试", "project": "/synthetic",
                   "parent_id": None, "state": "done", "last_started": 100, "updated_at": 110}
            older = dict(row, id="other-test", title="SessionGlow · 未审阅对照", state="failed", last_started=90)
            packet = {"instance_id": "review-test", "sequence": 1, "sessions": [row, older]}
            request("POST", packet)
            wait_state("done")
            time.sleep(0.9)
            click(1)
            assert wait_state("reviewed")["agent_state"] == "done"
            assert [r["id"] for r in request()["sessions"]] == ["other-test", "review-test"]
            print("PASS: actual mouse click marks completed task reviewed", flush=True)
            request("POST", dict(packet, sequence=2))
            wait_state("reviewed")
            saved = json.loads((directory / "sessions.json").read_text())
            assert saved[0]["reviewed_task"] == 100
            stop()
            start(directory)
            wait_state("reviewed")
            time.sleep(0.9)
            click(3)
            time.sleep(0.15)
            # The row menu has exactly one unread action; keyboard selects it.
            subprocess.run(["xdotool", "key", "Down", "Return"], check=True, timeout=3)
            wait_state("done")
            assert [r["id"] for r in request()["sessions"]] == ["review-test", "other-test"]
            stop()
            start(directory)
            wait_state("done")
            print("PASS: heartbeat/restart preserve review ordering; right-click restores unread priority and persists", flush=True)
            click(1)
            wait_state("reviewed")
            request("POST", dict(packet, sequence=3, sessions=[dict(row, state="running", last_started=200, updated_at=210)]))
            wait_state("running")
            request("POST", dict(packet, sequence=4, sessions=[dict(row, last_started=200, updated_at=220)]))
            assert not wait_state("done")["reviewed"]
            print("PASS: next task clears old review and requires a new acknowledgement", flush=True)
    finally:
        stop()
        subprocess.run(["xdotool", "mousemove", position["X"], position["Y"]], check=False)
        subprocess.run(["xdotool", "windowactivate", focus], check=False, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
