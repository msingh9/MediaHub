"""Background work started from the page: one command at a time, in its own process."""

from __future__ import annotations

import pathlib
import signal
import subprocess
import sys
import threading
from typing import Any


class Jobs:
    def __init__(self, data_dir: pathlib.Path, command: list[str] | None = None) -> None:
        self._log = pathlib.Path(data_dir) / "job.log"
        self._command = command or [sys.executable, "-m", "mediahub.cli"]
        self._lock = threading.Lock()
        self._waiting: list[list[str]] = []
        self._running: list[str] | None = None
        self._process: subprocess.Popen | None = None
        self._stopped = False
        self._last: dict[str, Any] | None = None

    def add(self, *args: str) -> None:
        """Run `mediahub ARGS` after the work that is already waiting."""
        job = list(args)
        with self._lock:
            if job in self._waiting or job == self._running:
                return
            self._waiting.append(job)
            if self._running is None:
                self._running = self._waiting.pop(0)
                threading.Thread(target=self._work, daemon=True).start()

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {"running": self._running, "waiting": list(self._waiting), "last": self._last}

    def stop(self) -> None:
        """Interrupt the work and drop what is waiting. Finished items stay finished."""
        with self._lock:
            self._waiting.clear()
            self._stopped = self._running is not None
            if self._process and self._process.poll() is None:
                self._process.send_signal(signal.SIGINT)

    def _work(self) -> None:
        while True:
            job = self._running
            code, text = 1, ""
            try:
                with self._log.open("w") as log:
                    with self._lock:
                        if not self._stopped:
                            self._process = subprocess.Popen(
                                [*self._command, *job], stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
                    if self._process:
                        code = self._process.wait()
                lines = [line.strip() for line in self._log.read_text(errors="replace").splitlines() if line.strip()]
                errors = [line for line in lines if line.startswith("Error")]
                text = (errors or lines or [""])[-1]
            except OSError as exc:
                text = str(exc)
            with self._lock:
                result = "stopped" if self._stopped else "done" if code == 0 else "failed"
                self._last = {"job": job, "result": result, "text": text if result == "failed" else ""}
                self._process, self._stopped = None, False
                self._running = self._waiting.pop(0) if self._waiting else None
                if self._running is None:
                    return
