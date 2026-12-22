"""System metrics, Java detection, and GitHub Codespaces environment helpers."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any


class SystemMonitor:
    """Samples CPU, RAM, disk, and Codespaces metadata with minimal overhead."""

    def __init__(self, disk_path: Path) -> None:
        self.disk_path = disk_path
        self._lock = threading.Lock()
        self._prev_total = 0
        self._prev_idle = 0
        self._java_info: dict[str, Any] | None = None
        self._read_cpu_raw()

    def _read_cpu_raw(self) -> tuple[int, int]:
        try:
            with open("/proc/stat", "r", encoding="utf-8") as fh:
                parts = fh.readline().split()[1:]
            vals = [int(x) for x in parts]
            idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
            total = sum(vals)
            return total, idle
        except (OSError, ValueError, IndexError):
            return 0, 0

    def cpu_percent(self) -> float:
        with self._lock:
            total, idle = self._read_cpu_raw()
            d_total = total - self._prev_total
            d_idle = idle - self._prev_idle
            self._prev_total, self._prev_idle = total, idle
            if d_total <= 0:
                return 0.0
            return round(max(0.0, min(100.0, (1.0 - d_idle / d_total) * 100.0)), 1)

    def memory_info(self) -> dict[str, int]:
        mem_total_kb = 0
        mem_avail_kb = 0
        try:
            with open("/proc/meminfo", "r", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("MemTotal:"):
                        mem_total_kb = int(line.split()[1])
                    elif line.startswith("MemAvailable:"):
                        mem_avail_kb = int(line.split()[1])
        except (OSError, ValueError):
            pass
        total_mb = mem_total_kb // 1024
        avail_mb = mem_avail_kb // 1024
        used_mb = max(0, total_mb - avail_mb)
        return {"totalMb": total_mb, "usedMb": used_mb, "availableMb": avail_mb}

    def disk_info(self) -> dict[str, int]:
        target = self.disk_path if self.disk_path.exists() else Path("/")
        try:
            usage = shutil.disk_usage(target)
            return {
                "totalBytes": usage.total,
                "usedBytes": usage.used,
                "freeBytes": usage.free,
            }
        except OSError:
            return {"totalBytes": 0, "usedBytes": 0, "freeBytes": 0}

    def dir_size_bytes(self, path: Path) -> int:
        if not path.exists():
            return 0
        total = 0
        try:
            for root, _, files in os.walk(path):
                for name in files:
                    fp = os.path.join(root, name)
                    try:
                        total += os.path.getsize(fp)
                    except OSError:
                        pass
        except OSError:
            pass
        return total

    def detect_java(self, refresh: bool = False) -> dict[str, Any]:
        if self._java_info is not None and not refresh:
            return self._java_info
        java_bin = shutil.which("java")
        if not java_bin:
            self._java_info = {"available": False, "version": "Not installed", "major": 0, "path": ""}
            return self._java_info
        try:
            proc = subprocess.run(
                [java_bin, "-version"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            out = (proc.stderr or proc.stdout or "").strip()
            first = out.splitlines()[0] if out else "Unknown"
            match = re.search(r'"(\d+)(?:\.(\d+))?', first)
            major = 0
            if match:
                major = int(match.group(1))
                if major == 1 and match.group(2):
                    major = int(match.group(2))
            self._java_info = {
                "available": True,
                "version": first,
                "major": major,
                "path": java_bin,
            }
        except (OSError, subprocess.SubprocessError):
            self._java_info = {"available": False, "version": "Error checking Java", "major": 0, "path": java_bin}
        return self._java_info

    def codespace_info(self) -> dict[str, Any]:
        name = os.environ.get("CODESPACE_NAME", "")
        domain = os.environ.get("GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN", "")
        repo = os.environ.get("GITHUB_REPOSITORY", "")
        return {
            "isCodespace": bool(name),
            "name": name,
            "domain": domain,
            "repository": repo,
            "cpuCores": os.cpu_count() or 1,
        }

    def snapshot(self, panel_started_at: float) -> dict[str, Any]:
        return {
            "timestamp": int(time.time() * 1000),
            "cpuPercent": self.cpu_percent(),
            "memory": self.memory_info(),
            "disk": self.disk_info(),
            "serverDirBytes": self.dir_size_bytes(self.disk_path),
            "panelUptimeSeconds": int(max(0.0, time.time() - panel_started_at)),
            "cpuCores": os.cpu_count() or 1,
        }
