"""Exercise a signed disposable SwiftUI app with real Core Audio and Qwen 9B."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import signal
import socket
import sqlite3
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
APP = HERE / "runs/fixture/Lifecycle Fixture.app/Contents/MacOS/InterviewCopilot"
CASES = ("close-window", "quit-generating", "quit-listening", "restart", "backend-crash", "transport-recovery")


def process_table():
    out = subprocess.check_output(["/bin/ps", "-axo", "pid=,ppid=,lstart=,comm="], text=True,
                                  env=os.environ | {"LC_ALL": "C"})
    result = {}
    for line in out.splitlines():
        pid, parent, weekday, month, day, clock, year, command = line.split(maxsplit=7)
        result[int(pid)] = (int(parent), f"{weekday} {month} {day} {clock} {year}", Path(command).name)
    return result


def descendants(processes, root):
    known = {root}
    while True:
        children = {pid for pid, row in processes.items() if row[0] in known}
        if children <= known:
            return {pid: processes[pid] for pid in known if pid != root and pid in processes}
        known.update(children)


def same_process(states, pid, row):
    return pid in states and states[pid][1:] == row[1:]


async def relay(port):
    async def proxy(client, output):
        try:
            server, upstream = await asyncio.open_connection("127.0.0.1", 1234)
        except OSError:
            output.close()
            return

        async def copy(reader, writer):
            while buffer := await reader.read(65536):
                writer.write(buffer)
                await writer.drain()

        tasks = [asyncio.create_task(copy(client, upstream)), asyncio.create_task(copy(server, output))]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            upstream.close()
            output.close()

    async with await asyncio.start_server(proxy, "127.0.0.1", port) as server:
        print("ready", flush=True)
        await server.serve_forever()


def launch_relay(port):
    process = subprocess.Popen([sys.executable, __file__, "--relay", str(port)], stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, text=True)
    if process.stdout.readline().strip() != "ready":
        if process.poll() is None:
            process.kill()
        process.wait(timeout=3)
        raise RuntimeError("The disposable relay did not bind.")
    return process


def history(directory):
    database = directory / "history/sessions.sqlite3"
    if not database.exists():
        return {}
    with sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True) as db:
        return {"integrity": db.execute("PRAGMA integrity_check").fetchone()[0],
                "sessions": [row[0] for row in db.execute("SELECT status FROM sessions ORDER BY rowid")],
                "generations": [json.loads(row[0])["status"] for row in db.execute("SELECT payload FROM generations ORDER BY rowid")],
                "completed_text_present": sum(bool(item["response"].strip()) for item in
                    (json.loads(row[0]) for row in db.execute("SELECT payload FROM generations"))
                    if item["status"] == "completed")}


def run_case(scenario, directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    env = os.environ | {"IC_LIFECYCLE_CASE": scenario, "IC_LIFECYCLE_PROJECT": str(ROOT),
                        "IC_LIFECYCLE_DIRECTORY": str(directory.resolve()), "IC_TEMPERATURE": "0"}
    relay_process = None
    relay_pids = []
    port = None
    if scenario == "transport-recovery":
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        relay_process = launch_relay(port)
        relay_pids.append(relay_process.pid)
        env["IC_LIFECYCLE_ENDPOINT"] = f"http://127.0.0.1:{port}/v1"
    before = process_table()
    seen = {}
    marks = []
    injected = None
    cursor = 0
    timed_out = False
    started = time.monotonic()
    with (directory / "events.jsonl").open("w") as stdout, (directory / "events.jsonl").open() as reader, \
         (directory / "stderr.log").open("w") as stderr:
        app = subprocess.Popen([str(APP)], cwd=ROOT, env=env, stdout=stdout, stderr=stderr)
        try:
            while time.monotonic() - started < 165:
                table = process_table()
                owned = descendants(table, app.pid)
                seen.update(owned)
                for line in reader:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    marks.append(event)
                for event in marks[cursor:]:
                    kind = event["event"]
                    if kind == "inject-owned-backend-crash":
                        candidates = [pid for pid, row in owned.items() if row[0] == app.pid and row[2].startswith("python")]
                        if len(candidates) != 1:
                            raise RuntimeError(f"Expected one owned Python process, received {len(candidates)}")
                        injected = candidates[0]
                        os.kill(injected, signal.SIGKILL)
                    elif kind == "inject-owned-relay-crash":
                        injected = relay_process.pid
                        relay_process.kill()
                        relay_process.wait(timeout=3)
                    elif kind == "transcript-while-disconnected":
                        relay_process = launch_relay(port)
                        relay_pids.append(relay_process.pid)
                        (directory / "relay-ready").touch()
                cursor = len(marks)
                if app.poll() is not None:
                    break
                time.sleep(.075)
            else:
                timed_out = True
        finally:
            if app.poll() is None:
                app.terminate()
                try:
                    app.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    app.kill()
                    app.wait(timeout=3)
            if relay_process is not None and relay_process.poll() is None:
                relay_process.terminate()
                relay_process.wait(timeout=3)

    post = process_table()
    surviving = [pid for pid, row in seen.items() if same_process(post, pid, row)]
    for pid in surviving:
        if same_process(process_table(), pid, seen[pid]):
            os.kill(pid, signal.SIGKILL)
    result = {"scenario": scenario, "seconds": time.monotonic()-started, "app_pid": app.pid,
              "app_exit": app.returncode, "timed_out": timed_out, "owned_processes": {pid: row[2] for pid, row in seen.items()},
              "surviving_before_fixture_cleanup": surviving, "fault_pid": injected, "relay_pids": relay_pids,
              "shared_lm_unchanged": all(same_process(post, pid, row) for pid, row in before.items() if row[2] == "LM Studio"),
              "history": history(directory), "events": [mark["event"] for mark in marks]}
    (directory / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    required = {
        "close-window": ("closing-last-window", "termination-cleaned"),
        "quit-generating": ("command-q-dispatch", "termination-cleaned"),
        "quit-listening": ("command-q-dispatch", "termination-cleaned"),
        "restart": ("session-stopped-window-open", "restarted-and-stopped"),
        "backend-crash": ("backend-crash-observed", "restarted-and-stopped"),
        "transport-recovery": ("transcript-while-disconnected", "same-session-recovery"),
    }[scenario]
    archive = result["history"]
    expected = {
        "close-window": ["completed", "cancelled"], "quit-generating": ["completed", "cancelled"],
        "quit-listening": [], "restart": ["completed", "completed"],
        "backend-crash": ["completed", "interrupted", "completed"],
        "transport-recovery": ["completed", "failed", "completed"],
    }[scenario]
    expected_sessions = ["interrupted", "completed"] if scenario == "backend-crash" else (
        ["completed", "completed"] if scenario == "restart" else ["completed"])
    valid = (not timed_out and app.returncode == 0 and not surviving and result["shared_lm_unchanged"]
             and "fixture-failed" not in result["events"]
             and all(mark in result["events"] for mark in required) and archive.get("integrity") == "ok"
             and archive.get("sessions") == expected_sessions
             and archive.get("generations") == expected and archive["completed_text_present"] == expected.count("completed"))
    result["verified"] = valid
    (directory / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(scenario, "PASS" if valid else "FAIL", result["seconds"], flush=True)
    return valid


if __name__ == "__main__":
    if sys.argv[1:2] == ["--relay"]:
        asyncio.run(relay(int(sys.argv[2])))
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("directory", type=Path)
        parser.add_argument("--case", choices=CASES, action="append")
        args = parser.parse_args()
        os.umask(0o077)
        results = [run_case(case, args.directory / case) for case in (args.case or CASES)]
        raise SystemExit(0 if all(results) else 1)
