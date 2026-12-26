"""Local, bounded operational samples. Never record paths, user data or error text."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time

from app.services import thumbnails
from app.services.hardware import memory_runtime

logger = logging.getLogger(__name__)
KEEP_HOURS = 7 * 24
LIMIT = 256 * 1024
_KEYS = frozenset({
    "at", "started", "uptime", "free", "available_ram", "rss", "io_wait", "pending", "running",
    "failed_tasks", "hits", "generated", "failed", "repaired", "render_ms",
})


def _io_wait():
    """Percentage of time with tasks stalled on I/O over the last minute (basis points)."""
    try:
        for line in Path("/proc/pressure/io").read_text().splitlines():
            if line.startswith("some "):
                fields = dict(item.split("=", 1) for item in line.split()[1:])
                pressure = float(fields["avg60"])
                if 0 <= pressure <= 100:
                    return round(pressure * 100)
    except (OSError, KeyError, ValueError):
        pass
    return None


def _rss():
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) * 1024
    except (OSError, IndexError, ValueError):
        pass
    return 0  # Not reported on non-Linux hosts.


class RuntimeHistory:
    def __init__(self, settings, database):
        self.path = settings.data_dir / "runtime-history.json"
        self.database = database
        self.started = int(time.time())
        self.clock = time.monotonic()
        self.write_failed = False
        self.lock = threading.Lock()

    def current(self):
        tasks = {r["status"]: r["n"] for r in self.database.fetchall(
            "SELECT status, count(*) AS n FROM tasks WHERE status IN ('pending','running','failed') GROUP BY status"
        )}
        return {
            "at": int(time.time()), "started": self.started, "uptime": int(time.monotonic() - self.clock),
            "free": shutil.disk_usage(self.path.parent).free, "rss": _rss(),
            "available_ram": memory_runtime()["available_bytes"], "io_wait": _io_wait(),
            "pending": tasks.get("pending", 0), "running": tasks.get("running", 0),
            "failed_tasks": tasks.get("failed", 0), **thumbnails.metrics(),
        }

    def _read(self, now):
        try:
            if self.path.is_symlink() or not self.path.is_file():
                return []
            with self.path.open("rb") as stream:
                data = stream.read(LIMIT + 1)
            rows = json.loads(data) if len(data) <= LIMIT else []
        except (ValueError, RecursionError):
            return []
        if not isinstance(rows, list):
            return []
        cutoff = now - KEEP_HOURS * 3600
        return [row for row in rows[-KEEP_HOURS:] if isinstance(row, dict) and row.keys() == _KEYS
                and all(type(val) is int and 0 <= val < 2**53 for key, val in row.items() if key != "io_wait")
                and (row["io_wait"] is None or (type(row["io_wait"]) is int and 0 <= row["io_wait"] <= 10000))
                and cutoff < row["at"] <= now]

    def record(self):
        """Called by hourly maintenance. A full or read-only disk cannot block normal use."""
        try:
            with self.lock:
                current = self.current()
                rows = self._read(current["at"])
                # Replace a duplicate hourly run, but distinguish restarts in the same hour.
                if (rows and rows[-1]["at"] // 3600 == current["at"] // 3600
                        and rows[-1]["started"] == current["started"]):
                    rows.pop()
                rows.append(current)
                with tempfile.TemporaryDirectory(dir=self.path.parent, prefix=".runtime-") as directory:
                    draft = Path(directory) / "samples"
                    draft.write_text(json.dumps(rows[-KEEP_HOURS:], separators=(",", ":")), encoding="utf-8")
                    os.chmod(draft, 0o600)
                    os.replace(draft, self.path)
                self.write_failed = False
        except Exception:
            self.write_failed = True
            logger.warning("运行统计暂时无法保存", exc_info=True)

    def report(self):
        with self.lock:
            current = self.current()
            try:
                samples = self._read(current["at"])
            except OSError:
                return {"current": current, "samples": [], "history_unavailable": True}
            return {"current": current, "samples": samples, "history_unavailable": self.write_failed}
