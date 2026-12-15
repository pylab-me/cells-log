"""Repeatable CPU/latency logging benchmark: cells-log vs stdlib baseline.

The stdlib rows build the equivalent payload (same JSON keys and fields)
with a hand-written formatter, StreamHandler/TimedRotatingFileHandler
sinks, and QueueHandler/QueueListener for queued mode, so the delta is
the cells-log layer cost rather than a format difference.

Run against any source tree with:
    PYTHONPATH=. python benchmarks/logging_benchmark.py --count 12000 --repeats 5
    PYTHONPATH=. python benchmarks/logging_benchmark.py --count 12000 --profile

For baseline comparisons, execute the SAME benchmark script under the same
interpreter and hardware, with PYTHONPATH pointing at the respective checkout.
"""

from __future__ import annotations

import argparse
import cProfile
import io
import json
import logging
import logging.handlers
import os
import pstats
import queue
import statistics
import sys
import tempfile
import time
from contextlib import redirect_stdout
from pathlib import Path

from cells.log import LogConfig
from cells.log.manager import LogManager


def run_once(count: int, *, queued: bool, sink: str) -> dict[str, float | int | bool]:
    """Measure producer/drain time across console, aggregate and module sinks."""
    with tempfile.TemporaryDirectory(prefix="cells-bench-") as directory:
        manager = LogManager()
        config = LogConfig(
            app_name="bench",
            enable_console=(sink in {"null", "dual", "triple"}),
            console_to_stderr=False,
            enable_total_file=(sink in {"file", "dual", "triple"}),
            enable_module_file=(sink in {"module", "triple"}),
            log_dir=Path(directory),
            use_queue=queued,
            queue_capacity=count * 2,
            console_include_fields=True,
        )
        manager.configure(config)
        log = manager.get_logger("bench.worker")
        start = time.perf_counter_ns()
        for i in range(count):
            log.info("measurement", iteration=i, latency_ms=1.25, status="success")
        producer_end = time.perf_counter_ns()
        if queued:
            stats = manager.get_queue_stats()
        else:
            stats = {"dropped_records": 0}
        manager.shutdown()
        end = time.perf_counter_ns()
        return {
            "queued": queued,
            "sink": sink,
            "producer_us_per_event": (producer_end - start) / count / 1000,
            "end_to_end_us_per_event": (end - start) / count / 1000,
            "dropped": stats["dropped_records"],
        }


class _StdlibJsonFormatter(logging.Formatter):
    """Render the same JSON payload shape cells-log emits, stdlib only."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp_ms": int(record.created * 1000),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "trace_id": "system",
            "path": f"{record.pathname}:{record.lineno}",
            "func": record.funcName,
            "fields": {
                "channel": "bench.worker",
                "log_tag": "bench_worker",
                "iteration": record.iteration,
                "latency_ms": record.latency_ms,
                "status": record.status,
            },
        }
        return json.dumps(payload, ensure_ascii=False, default=str)


def run_stdlib_once(count: int, *, queued: bool, sink: str) -> dict[str, float | int | bool]:
    """Measure the stdlib equivalent of the null/file/dual cells profiles."""
    with tempfile.TemporaryDirectory(prefix="stdlib-bench-") as directory:
        formatter = _StdlibJsonFormatter()
        handlers: list[logging.Handler] = []
        if sink in {"null", "dual"}:
            console = logging.StreamHandler(sys.stdout)
            console.setFormatter(formatter)
            handlers.append(console)
        if sink in {"file", "dual"}:
            file_handler = logging.handlers.TimedRotatingFileHandler(
                Path(directory) / "bench.log", when="midnight", encoding="utf-8"
            )
            file_handler.setFormatter(formatter)
            handlers.append(file_handler)
        logger = logging.getLogger("bench.worker.stdlib")
        logger.handlers.clear()
        logger.setLevel(logging.INFO)
        logger.propagate = False
        listener = None
        if queued:
            log_queue: queue.Queue[logging.LogRecord] = queue.Queue(maxsize=count * 2)
            logger.addHandler(logging.handlers.QueueHandler(log_queue))
            listener = logging.handlers.QueueListener(log_queue, *handlers)
            listener.start()
        else:
            for handler in handlers:
                logger.addHandler(handler)
        start = time.perf_counter_ns()
        for i in range(count):
            logger.info(
                "measurement",
                extra={"iteration": i, "latency_ms": 1.25, "status": "success"},
            )
        producer_end = time.perf_counter_ns()
        if listener is not None:
            listener.stop()
        for handler in handlers:
            handler.flush()
            handler.close()
        logger.handlers.clear()
        end = time.perf_counter_ns()
        return {
            "queued": queued,
            "sink": sink,
            "producer_us_per_event": (producer_end - start) / count / 1000,
            "end_to_end_us_per_event": (end - start) / count / 1000,
            "dropped": 0,
        }


def main() -> None:
    """Run each work profile multiple times and report medians as newline JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=12000)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--profile", action="store_true")
    args = parser.parse_args()
    if args.count < 1 or args.repeats < 1:
        parser.error("count and repeats must be >= 1")
    results = []
    profiles = [("cells", sink) for sink in ("null", "file", "dual", "module", "triple")] + [
        ("stdlib", sink) for sink in ("null", "file", "dual")
    ]
    with open(os.devnull, "w", encoding="utf-8") as null, redirect_stdout(null):
        for impl, sink in profiles:
            for queued in (False, True):
                for _ in range(1 if args.profile else args.repeats):
                    if args.profile:
                        profiler = cProfile.Profile()
                        profiler.enable()
                    run = run_once if impl == "cells" else run_stdlib_once
                    result = run(args.count, queued=queued, sink=sink)
                    if args.profile:
                        profiler.disable()
                        report = io.StringIO()
                        pstats.Stats(profiler, stream=report).sort_stats("cumtime").print_stats(20)
                        print(
                            f"PROFILE impl={impl}, sink={sink}, queued={queued}\n"
                            f"{report.getvalue()}",
                            file=sys.stderr,
                        )
                    results.append({"impl": impl, **result})
    for impl, sink in profiles:
        for queued in (False, True):
            rows = [
                r
                for r in results
                if r["impl"] == impl and r["sink"] == sink and r["queued"] == queued
            ]
            print(
                json.dumps(
                    {
                        "impl": impl,
                        "sink": sink,
                        "queued": queued,
                        "count": args.count,
                        "repeats": len(rows),
                        "producer_us_per_event_median": round(
                            statistics.median(r["producer_us_per_event"] for r in rows), 3
                        ),
                        "end_to_end_us_per_event_median": round(
                            statistics.median(r["end_to_end_us_per_event"] for r in rows), 3
                        ),
                        "dropped_max": max(r["dropped"] for r in rows),
                    },
                    sort_keys=True,
                )
            )


if __name__ == "__main__":
    main()
