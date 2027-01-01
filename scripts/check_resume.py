#!/usr/bin/env python3
"""Interrupt an ingest run and verify nothing is marked failed."""

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run_ingest():
    """Start the ingest command and return the process."""
    cmd = [
        sys.executable, "-u", "-m", "mediahub.cli",
        "ingest", "sample-media", "--limit", "10",
    ]
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        cwd=ROOT,
    )
    return proc


def wait_for_describe(proc):
    """Read stdout until we see 'Describe 3/'."""
    buf = ""
    while True:
        line = proc.stdout.readline()
        if not line:
            break
        buf += line
        if "Describe 3/" in buf:
            return


def print_status():
    """Run `python -m mediahub.cli status` and print its output."""
    result = subprocess.run(
        [sys.executable, "-m", "mediahub.cli", "status"],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    print("=== status ===")
    print(result.stdout)
    if result.stderr:
        print(result.stderr)
    print("==============")


def main():
    # First run: interrupt during describe
    proc = run_ingest()
    wait_for_describe(proc)
    proc.send_signal(subprocess.signal.SIGINT)
    proc.wait()

    print("After first run (interrupted):")
    print_status()

    # Second run: should complete normally, nothing failed
    proc2 = run_ingest()
    proc2.wait()

    print("After second run:")
    print_status()


if __name__ == "__main__":
    main()
