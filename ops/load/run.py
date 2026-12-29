"""The load test, from an empty database to a table: python -m ops.load.run [--quick | --rates 60,720] [--threads N]

  1. 60 questions a minute for 30 minutes (test E10 of docs/enterprise-guide.md)
  2. then a higher rate every 90 seconds, up to 3,600 a minute

It makes its own database and its own server, both on this computer, and removes them at the end. It never starts against a server
that somebody else started. No model is called: see ops/load/server.py for what that means for the result.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import subprocess
import sys
import threading
import time
import urllib.request
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import psutil
import psycopg

from engine.settings import worker_threads

ROOT = Path(__file__).resolve().parents[2]
SERVER = "postgresql://postgres@127.0.0.1:54329"
DATABASE = "phase5_load"
PORT = 8471
STEPS = [120, 240, 480, 720, 960, 1200, 1500, 1800, 2400, 3600]


def percentile(values: list[float], share: float) -> float | None:
    values = sorted(values)
    return round(values[min(len(values) - 1, int(share * len(values)))], 1) if values else None


def watch(process: psutil.Process, samples: list[dict], stop: threading.Event) -> None:
    with psycopg.connect(f"{SERVER}/postgres", autocommit=True) as db:
        process.cpu_percent()
        while not stop.wait(5):
            query = "SELECT coalesce(state, 'none'), count(*) FROM pg_stat_activity WHERE datname = %s GROUP BY 1"
            states = dict(db.execute(query, (DATABASE,)).fetchall())
            started = time.perf_counter()
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=20).read()
                health = round((time.perf_counter() - started) * 1000, 1)
            except OSError:
                health = None
            samples.append({
                "at": time.time(), "mb": round(process.memory_info().rss / 2**20, 1), "cpu": process.cpu_percent(),
                "threads": process.num_threads(), "connections": sum(states.values()), "active": states.get("active", 0),
                "health_ms": health})


def summary(stages: list[list[int]], requests: list[tuple[float, str, float, str]], samples: list[dict]) -> list[dict]:
    rows, start = [], min(at for at, *_ in requests)
    for rate, seconds in stages:
        settle = min(20, seconds / 4)  # people arrive in the first seconds of a stage
        inside = [r for r in requests if start + settle <= r[0] < start + seconds]
        during = [s for s in samples if start + settle <= s["at"] < start + seconds]
        asks = [r for r in inside if r[1] == "ask"]
        errors = Counter(r[3] for r in asks if r[3])
        times = {name: [r[2] for r in inside if r[1] == name] for name in ("ask", "safety notice", "open a source", "feedback")}
        rows.append({
            "offered_per_minute": rate, "answered_per_minute": round(len(asks) / (seconds - settle) * 60, 1),
            "asked": len(asks), "errors": sum(errors.values()),
            "error_share": round(sum(errors.values()) / len(asks), 5) if asks else None, "error_kinds": dict(errors),
            "ms": {name: {"p50": percentile(v, 0.5), "p95": percentile(v, 0.95), "max": percentile(v, 1)}
                   for name, v in times.items() if v},
            "health_ms_max": max((s["health_ms"] for s in during if s["health_ms"] is not None), default=None),
            "memory_mb": [min(s["mb"] for s in during), max(s["mb"] for s in during)] if during else None,
            "cpu_percent_median": percentile([s["cpu"] for s in during], 0.5),
            **{f"{name}_max": max((s[name] for s in during), default=None) for name in ("threads", "connections", "active")},
        })
        start += seconds
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m ops.load.run", description=__doc__.split("\n")[0])
    parser.add_argument("--quick", action="store_true", help="20 seconds a stage, to check the test itself")
    parser.add_argument("--rates", type=lambda text: [int(rate) for rate in text.split(",")], help="only these, 90 seconds each")
    parser.add_argument("--threads", type=int, help="worker threads of the server. ASSISTANT_THREADS or its default if left out")
    parser.add_argument("--out", type=Path, default=ROOT / ".local/load")
    arguments = parser.parse_args()
    stages = [[60, 20], [240, 20], [1500, 20]] if arguments.quick else [[60, 1800], *([rate, 90] for rate in STEPS)]
    if arguments.rates:
        stages = [[rate, 90] for rate in arguments.rates]
    threads = arguments.threads or worker_threads()
    out = arguments.out
    out.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "DATABASE_URL": f"{SERVER}/{DATABASE}", "ASSISTANT_ENV": "development",
           "ASSISTANT_DEV_SIGN_IN": "1", "ASSISTANT_STAND_IN": "1", "ASSISTANT_OFF_FILE": str(out / "off"),
           "LOAD_STAGES": json.dumps(stages), "LOAD_REQUESTS": str(out / "requests.csv"),
           "ASSISTANT_THREADS": str(threads),
           "OPENROUTER_API_KEY": "", "ANTHROPIC_API_KEY": ""}  # the server puts a made-up key here and sends nothing
    with psycopg.connect(f"{SERVER}/postgres", autocommit=True) as db:
        db.execute(f'DROP DATABASE IF EXISTS "{DATABASE}" WITH (FORCE)')
        db.execute(f'CREATE DATABASE "{DATABASE}"')
    server = None
    try:
        for module in (["db.migrate"], ["engine", "load"]):
            subprocess.run([sys.executable, "-m", *module], cwd=ROOT, env=env, check=True, stdout=subprocess.DEVNULL)  # noqa: S603
        with (out / "server.log").open("w") as log:
            server = subprocess.Popen(  # noqa: S603
                [sys.executable, "-m", "uvicorn", "ops.load.server:app", "--host", "127.0.0.1", "--port", str(PORT),
                 "--log-config", "ops/logging.json"],
                cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
        for _ in range(100):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=1).read()
                break
            except OSError:
                if server.poll() is not None:
                    raise SystemExit(f"the server did not start, see {out / 'server.log'}") from None
                time.sleep(0.2)
        samples: list[dict] = []
        stop = threading.Event()
        watcher = threading.Thread(target=watch, args=(psutil.Process(server.pid), samples, stop))
        watcher.start()
        with (out / "locust.log").open("w") as log:
            subprocess.run(  # noqa: S603
                [sys.executable, "-W", "ignore", "-m", "locust", "-f", "ops/load/locustfile.py", "--headless", "--only-summary",
                 "--host", f"http://127.0.0.1:{PORT}", "--stop-timeout", "30"],
                cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, check=False)
        stop.set()
        watcher.join()
        with (out / "requests.csv").open(encoding="utf-8") as file:
            requests = [(float(at), name, float(ms), error) for at, name, ms, error in csv.reader(file)]
        result = {
            "measured": "Our own system on one computer, with one server process. The model is a stand-in with a random delay, "
                        "so this says nothing about the provider",
            "written_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "machine": f"{platform.machine()}, {os.cpu_count()} cores", "model_delay": "lognormal, median 2.21 s, P95 3.35 s",
            "quick": arguments.quick, "worker_threads": threads, "stages": summary(stages, requests, samples)}
        (out / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        (out / "samples.json").write_text(json.dumps(samples), encoding="utf-8")
        for row in result["stages"]:
            names = ("offered_per_minute", "answered_per_minute", "errors", "memory_mb", "connections_max", "health_ms_max")
            print(*(row[name] for name in names), row["ms"].get("ask"))
    finally:
        if server and server.poll() is None:
            server.terminate()
            server.wait(20)
        with psycopg.connect(f"{SERVER}/postgres", autocommit=True) as db:
            db.execute(f'DROP DATABASE IF EXISTS "{DATABASE}" WITH (FORCE)')
    return 0


if __name__ == "__main__":
    sys.exit(main())
