"""Command line of the scanner. Every option can also be set with an environment variable (see README.md)."""

import argparse
import os
import signal
import sqlite3
import sys
import time

from . import __version__
from .run import ScanError, Scanner
from .state import AlreadyRunning, State


def available_memory_mb():
    """The memory limit of the container, or what is free on the machine if it is lower."""
    with open("/proc/meminfo", encoding="ascii") as f:
        values = {line.split(":")[0]: int(line.split()[1]) // 1024 for line in f}
    available = values["MemAvailable"]
    for path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            with open(path, encoding="ascii") as f:
                available = min(available, int(f.read()) // 2**20)
        except (OSError, ValueError):
            pass  # no such file, or "max"
    return available


def parse_settings(arguments, environ):
    def env(name, default):
        return environ.get(name) or default

    def switch(text):
        if text.lower() not in ("1", "0", "true", "false", "yes", "no", "on", "off"):
            raise argparse.ArgumentTypeError(f"{text!r} is not a yes/no value")
        return text.lower() in ("1", "true", "yes", "on")

    parser = argparse.ArgumentParser(prog="mx_scanner", description="Finds the loop points and the beats of a music library.")
    parser.add_argument("--output", choices=["sidecar", "tags", "both", "none"], default=env("MX_OUTPUT", "sidecar"),
                        help="where to write the loops; none = report only (default: sidecar) [MX_OUTPUT]")
    parser.add_argument("--path", default=env("MX_PATH", ""),
                        help="only this file or folder, or pattern such as 'AC-DC/*', relative to the music folder [MX_PATH]")
    parser.add_argument("--force", nargs="?", const="1", type=switch, default=env("MX_FORCE", "0"),
                        help="scan the unchanged files again [MX_FORCE]")
    parser.add_argument("--beats", type=switch, default=env("MX_BEATS", "1"),
                        help="look for the beats too (default: 1) [MX_BEATS]")
    parser.add_argument("--min-score", type=float, default=env("MX_MIN_SCORE", "0.95"),
                        help="lowest score of an accepted loop (default: 0.95) [MX_MIN_SCORE]")
    parser.add_argument("--suggest-score", type=float, default=env("MX_SUGGEST_SCORE", "0.85"),
                        help="lowest score of a suggested loop (default: 0.85) [MX_SUGGEST_SCORE]")
    parser.add_argument("--max-loops", type=int, default=env("MX_MAX_LOOPS", "5"),
                        help="most loops per track, manual ones included (default: 5) [MX_MAX_LOOPS]")
    parser.add_argument("--jobs", type=int, default=env("MX_JOBS", "0"),
                        help="files analyzed at the same time (default: 0 = from the processors and the memory) [MX_JOBS]")
    parser.add_argument("--memory", type=int, default=env("MX_MEMORY", "0"),
                        help="memory the analyses may use together, in MB (default: 0 = 80%% of what is free) [MX_MEMORY]")
    parser.add_argument("--timeout", type=float, default=env("MX_TIMEOUT", "1800"),
                        help="longest analysis of one file, in seconds (default: 1800) [MX_TIMEOUT]")
    parser.add_argument("--music", default=env("MX_MUSIC", "/music"), help="music folder (default: /music) [MX_MUSIC]")
    parser.add_argument("--state", default=env("MX_STATE", "/state"), help="state folder (default: /state) [MX_STATE]")
    settings = parser.parse_args(arguments)
    if settings.output not in ("sidecar", "tags", "both", "none"):  # argparse does not check defaults
        parser.error(f"unknown output {settings.output!r}")
    if not (0 <= settings.min_score <= 1 and 0 <= settings.suggest_score <= 1):
        parser.error("the scores must be between 0 and 1")
    if min(settings.max_loops, settings.jobs, settings.memory) < 0 or not settings.timeout > 0:
        parser.error("max-loops, jobs and memory cannot be negative, and timeout must be positive")

    settings.cpus = len(os.sched_getaffinity(0))
    settings.memory = settings.memory or available_memory_mb() * 8 // 10
    settings.jobs = settings.jobs or max(1, min(settings.cpus // 4, settings.memory // 2000))
    return settings


def main():
    settings = parse_settings(sys.argv[1:], os.environ)
    sys.stdout.reconfigure(line_buffering=True, errors="backslashreplace")
    print(f"Music Extender scanner {__version__}: output {settings.output}, {settings.jobs} jobs on {settings.cpus} "
          f"processors, {settings.memory} MB")
    try:
        state = State(settings.state, settings.output)
    except AlreadyRunning:
        sys.exit("ERROR: another scan is running with the same state folder")
    except (OSError, sqlite3.Error) as e:
        sys.exit(f"ERROR: cannot use the state folder {settings.state}: {e}")

    signal.signal(signal.SIGTERM, signal.default_int_handler)  # "docker stop" ends like Ctrl+C
    scanner = Scanner(settings, state)
    started = time.monotonic()
    code = 0
    try:
        counts = scanner.run()
        print(f"Report: {state.write_report()}")
        names = {"accepted": "with accepted loops", "suggested": "with suggestions only", "no-loop": "without loop",
                 "unreadable-loops": "with unreadable existing loops, left untouched",
                 "shared-sidecar": "left alone for the loops of a file with the same name", "failed": "failed",
                 "unchanged": "unchanged"}
        print(f"Done in {(time.monotonic() - started) / 60:.1f} min: "
              + ", ".join(f"{counts.get(key, 0)} {name}" for key, name in names.items() if counts.get(key) or key == "failed"))
    except ScanError as e:
        code = f"ERROR: {e}"
    except (OSError, sqlite3.Error) as e:  # e.g. the disk of the state folder is full
        scanner.stop()
        code = f"ERROR: the scan stopped, the next run goes on from here: {type(e).__name__}: {e}"
    except KeyboardInterrupt:
        scanner.stop()
        state.write_report()
        print("Interrupted: the next run goes on from here")
        code = 130
    state.close()
    sys.exit(code)


if __name__ == "__main__":
    main()
