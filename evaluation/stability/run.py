"""Run a real-audio Core replay and sample local resources on macOS."""
import argparse
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent


def output(*args):
    result = subprocess.run(args, text=True, capture_output=True, timeout=8)
    return result.stdout.strip() if result.returncode == 0 else None


def resources(root_pid, directory):
    groups = {}
    listing = output("/bin/ps", "-axo", "pid=,ppid=,rss=,%cpu=,comm=")
    processes = {}
    if listing is not None:
        for line in listing.splitlines():
            pid, parent, rss, cpu, executable = line.split(maxsplit=4)
            processes[int(pid)] = (int(parent), int(rss), float(cpu), executable)

    def descendants(roots):
        result = set(roots)
        while True:
            children = {pid for pid, row in processes.items() if row[0] in result}
            if children <= result:
                return result
            result.update(children)

    replay_tree = descendants([root_pid])
    lm_roots = [pid for pid, row in processes.items() if re.search(r"LM Studio|/lms$|llm-engine|lmstudio", row[3], re.I)]
    lm_tree = descendants(lm_roots)
    for pid, (_, rss, cpu, executable) in processes.items():
        name = Path(executable).name
        if pid == root_pid:
            group = "swift_core_replay"
        elif pid in replay_tree:
            if "swift-capture" in name:
                group = "swift_capture"
            elif "python" in name.lower():
                group = "python"
            else:
                group = "audio_and_other_children"
        elif pid in lm_tree:
            group = "lm_studio"
        elif name == "InterviewCopilot":
            group = "swiftui_other_instance"
        else:
            continue
        item = groups.setdefault(group, {"pid_count": 0, "rss_kib": 0, "cpu_pct": 0, "pids": []})
        item["pid_count"] += 1
        item["rss_kib"] += rss
        item["cpu_pct"] += cpu
        item["pids"].append(pid)
    pressure = output("/usr/bin/memory_pressure", "-Q") or ""
    percent = re.search(r"System-wide memory free percentage:\s*(\d+)%", pressure)
    vm = output("/usr/bin/vm_stat") or ""
    counters = {name.lower().replace(" ", "_"): int(value) for name, value in re.findall(r"^([^:\n]+):\s+(\d+)\.", vm, re.M)}
    accelerators = output("/usr/sbin/ioreg", "-r", "-c", "IOAccelerator", "-w", "0") or ""
    gpu = re.findall(r'"Device Utilization %"\s*=\s*(\d+)', accelerators)
    files = {path.name: path.stat().st_size for path in (directory / "history").glob("sessions.sqlite3*") if path.is_file()}
    return {"unix_s": time.time(), "processes_visible": len(processes) if listing else None,
            "groups": groups, "memory_free_pct": int(percent[1]) if percent else None, "vm_stat_pages": counters,
            "gpu_utilization_pct": int(gpu[0]) if len(gpu) == 1 else None,
            "sqlite_bytes": sum(files.values()), "sqlite_files": files}


def run(args):
    os.umask(0o077)
    directory = args.output.resolve()
    directory.mkdir(parents=True, exist_ok=False)
    env = os.environ | {"IC_STABILITY_TELEMETRY": str(directory / "prompt-context.jsonl"),
                        "IC_TEMPERATURE": "0", "IC_MAX_TOKENS": "384",
                        "PYTHONPATH": str(HERE / "telemetry") + (os.pathsep + os.environ["PYTHONPATH"] if os.environ.get("PYTHONPATH") else "")}
    environment = {"started_unix_s": time.time(), "seconds_requested": args.seconds, "sample_interval_s": args.interval,
                   "slots_requested": args.count, "audio_source": args.source, "fixture_voice": args.voice,
                   "fixture": Path(env.get("IC_STABILITY_FIXTURE", "questions.tsv")).name,
                   "macos": output("/usr/bin/sw_vers"), "hardware_model": output("/usr/sbin/sysctl", "-n", "hw.model"),
                   "memory_bytes": output("/usr/sbin/sysctl", "-n", "hw.memsize"),
                   "git_head": output("/usr/bin/git", "rev-parse", "HEAD"), "profile": "mobile",
                   "model": "qwen3.5-9b-mlx", "api": "native", "temperature": 0, "max_tokens": 384,
                   "voice_origin": "macOS TTS played by afplay through the real system audio path",
                   "ui_host": "Swift CLI harness using app Core, no SwiftUI window"}
    (directory / "environment.json").write_text(json.dumps(environment, indent=2) + "\n")
    with (directory / "driver.log").open("w") as log, (directory / "resources.jsonl").open("w", buffering=1) as resource_log:
        child = subprocess.Popen([str(args.replay.resolve()), str(directory), str(args.seconds), str(args.count),
                                  args.source, args.voice], cwd=ROOT, env=env, stdout=log, stderr=log,
                                 start_new_session=True)
        tick = time.monotonic()
        try:
            while child.poll() is None:
                resource_log.write(json.dumps(resources(child.pid, directory)) + "\n")
                tick += args.interval
                try:
                    child.wait(timeout=max(0.1, tick - time.monotonic()))
                except subprocess.TimeoutExpired:
                    pass
        except KeyboardInterrupt:
            os.killpg(child.pid, signal.SIGINT)
            try:
                child.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait(timeout=5)
        resource_log.write(json.dumps(resources(child.pid, directory)) + "\n")
    return child.returncode


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seconds", type=float, default=3600)
    parser.add_argument("--count", type=int, default=60)
    parser.add_argument("--interval", type=float, default=15)
    parser.add_argument("--source", default="system")
    parser.add_argument("--voice", default="Samantha")
    raise SystemExit(run(parser.parse_args()))
