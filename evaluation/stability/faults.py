"""Isolated faults for the production HTTP client, session framing and SQLite."""
import argparse
import asyncio
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))

from interview_copilot.config import Settings
from interview_copilot.llm.client import LLMClient
from test_live_protocol import QueuedSource, command, live


class SSEHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", "65536")
        self.end_headers()
        self.wfile.write(b'data: {"type":"message.delta","content":"Synthetic delta"}\n\n')
        self.wfile.flush()
        if self.server.mode == "timeout":
            time.sleep(.8)


async def transport(mode):
    source = QueuedSource()
    with ThreadingHTTPServer(("127.0.0.1", 0), SSEHandler) as server:
        server.mode = mode
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        client = LLMClient(replace(Settings.from_env(), base_url=f"http://127.0.0.1:{server.server_port}/v1",
                                   backend="native", read_timeout=.2, max_retries=0))
        errors = []

        async def stream(snapshot, metrics, emit):
            try:
                async for piece in client.astream_messages([
                    {"role": "system", "content": "Synthetic fixture only."},
                    {"role": "user", "content": "Synthetic fixture question."},
                ], metrics):
                    yield piece
            except Exception as error:
                errors.append(type(error).__name__)
                raise

        try:
            async with asyncio.timeout(5), live(source, stream=stream) as (writer, events, logs, task):
                os.write(writer, command("session.start", "start"))
                await events.wait_for("session.started")
                source.transcript("final", "one", "What is a widget?", 100)
                await events.wait_for("transcription.final")
                t = time.monotonic()
                os.write(writer, command("answer.request", "request"))
                failed = await events.wait_for("error")
                took_ms = round((time.monotonic() - t) * 1000, 3)
                assert failed.get("generation_id") and failed["payload"]["code"] == "answer_failed"
                source.transcript("final", "two", "What is a future?", 200)
                await events.wait_for("transcription.final")
                os.write(writer, command("session.stop", "stop"))
                assert await task == 0
                return {"mode": mode, "failure": failed["payload"], "client_error_class": errors,
                        "elapsed_ms": took_ms, "capture_continued": True, "source_closed": source.closed,
                        "stderr": logs.getvalue().strip()}
        finally:
            await client.aclose()
            server.shutdown()
            thread.join(timeout=2)


def persistence(directory):
    database = directory / "fault-history.sqlite3"
    with sqlite3.connect(database) as db:
        db.execute("CREATE TABLE evidence (text TEXT NOT NULL)")
        db.execute("INSERT INTO evidence VALUES ('committed synthetic checkpoint')")
    code = """
import sqlite3, sys, time
connection = sqlite3.connect(sys.argv[1])
connection.execute("PRAGMA journal_mode=DELETE")
connection.execute("BEGIN IMMEDIATE")
connection.execute("UPDATE evidence SET text='uncommitted synthetic replacement'")
print("transaction.open", flush=True)
time.sleep(30)
"""
    with subprocess.Popen([sys.executable, "-c", code, str(database)], stdout=subprocess.PIPE, text=True) as child:
        try:
            assert child.stdout.readline().strip() == "transaction.open"
            journal_existed = database.with_name(database.name + "-journal").exists()
            child.kill()
            child.wait(timeout=3)
        finally:
            if child.poll() is None:
                child.kill()
    with sqlite3.connect(database) as db:
        record = db.execute("SELECT text FROM evidence").fetchone()[0]
        integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
    assert journal_existed and integrity == "ok" and record == "committed synthetic checkpoint"
    return {"mode": "sqlite_engine_kill_during_uncommitted_update", "journal_existed": journal_existed,
            "integrity_check": integrity, "committed_checkpoint_preserved": True,
            "journal_remained": database.with_name(database.name + "-journal").exists()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    directory = parser.parse_args().directory
    directory.mkdir(parents=True, exist_ok=True)
    records = [asyncio.run(transport(mode)) for mode in ("drop", "timeout")] + [persistence(directory)]
    (directory / "isolated-faults.json").write_text(json.dumps(records, indent=2) + "\n")
