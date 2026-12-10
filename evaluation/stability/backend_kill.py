"""Kill a backend owned by a disposable replay, and check its archived outcome."""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

from summarize import jsonl


def run(directory):
    command = [sys.executable, "evaluation/stability/run.py", "--replay", "macos-app/.build/stability-replay",
               "--output", str(directory), "--seconds", "30", "--count", "1", "--interval", "1"]
    child = subprocess.Popen(command)
    killed = False
    pid = capture = None
    state = None
    try:
        until = time.monotonic() + 30
        while time.monotonic() < until and child.poll() is None:
            rows = jsonl(directory / "resources.jsonl")
            probes = jsonl(directory / "prompt-context.jsonl")
            events = jsonl(directory / "events.jsonl")
            if rows and probes and any(e["type"] == "retrieval.completed" for e in events):
                groups = rows[-1]["groups"]
                if groups.get("python") and groups.get("swift_capture"):
                    pid = probes[0]["pid"]
                    capture = groups["swift_capture"]["pids"][0]
                    assert groups["python"]["pids"] == [pid]
                    os.kill(pid, signal.SIGKILL)
                    killed = True
                    break
            time.sleep(.025)
        assert killed
        child.wait(timeout=45)
        events = jsonl(directory / "events.jsonl")
        state = next(e for e in events if e["type"] == "driver.stopped")
        history = next(e for e in events if e["type"] == "history.summary")
        alive = subprocess.run(["/bin/ps", "-p", str(capture), "-o", "pid="], capture_output=True).returncode == 0
        assert state["state"] == "Error" and history["status"] == "interrupted" and not alive
        (directory / "kill-result.json").write_text(json.dumps({
            "python_pid": pid, "capture_pid": capture, "capture_still_alive": alive,
            "state": state, "history": history, "driver_exit": child.returncode,
        }, indent=2) + "\n")
    finally:
        if child.poll() is None:
            child.send_signal(signal.SIGINT)
            child.wait(timeout=35)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    run(parser.parse_args().directory)
