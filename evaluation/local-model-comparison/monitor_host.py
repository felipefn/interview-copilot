"""Supplement unified-memory snapshots with the LM Studio headless daemon RSS."""

import json
import subprocess
from pathlib import Path
from time import sleep, time

RESULTS = Path(__file__).resolve().parent / "results"


def daemon_rss():
    processes = subprocess.check_output(["ps", "-axo", "pid=,rss=,comm="], text=True)
    records = []
    for line in processes.splitlines():
        fields = line.strip().split(maxsplit=2)
        if len(fields) == 3 and fields[2].endswith("/.lmstudio/.internal/utils/node"):
            records.append({"pid": int(fields[0]), "rss_kib": int(fields[1])})
    return records


if __name__ == "__main__":
    with (RESULTS / "daemon-rss.jsonl").open("x") as output:
        while not (RESULTS / "restored.json").exists():
            attempts = [
                json.loads(line) for line in (RESULTS / "attempts.jsonl").read_text().splitlines() if line.endswith("}")
            ]
            if attempts:
                active = attempts[-1]
                artifact = f"{active['model']}--{active['case']}.json"
                if not (RESULTS / artifact).exists():
                    output.write(json.dumps(active | {"unix_time": round(time(), 2), "processes": daemon_rss()}) + "\n")
                    output.flush()
            sleep(1)
