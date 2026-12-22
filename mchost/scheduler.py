"""Simple recurring schedule runner for MCHOST."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from .config import ConfigStore
from .files import create_backup
from .minecraft import MinecraftManager


class Scheduler:
    """Executes enabled interval tasks in a background thread."""

    def __init__(
        self,
        config: ConfigStore,
        mc: MinecraftManager,
        server_dir: Path,
        backups_dir: Path,
    ) -> None:
        self.config = config
        self.mc = mc
        self.server_dir = server_dir
        self.backups_dir = backups_dir
        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def start(self) -> None:
        if not self._thread.is_alive():
            self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def _loop(self) -> None:
        while not self._stop_event.wait(15):
            now = int(time.time() * 1000)
            schedules = self.config.get("schedules", [])
            changed = False
            for sched in schedules:
                if not sched.get("enabled"):
                    continue
                interval_ms = max(1, int(sched.get("intervalMinutes", 30))) * 60_000
                last_run = sched.get("lastRun")
                if last_run is not None and (now - int(last_run)) < interval_ms:
                    continue
                if sched.get("onlyWhenOnline", True) and self.mc.get_state()["state"] != "online":
                    continue
                sched["lastRun"] = now
                changed = True
                self.run_now(sched)
            if changed:
                self.config.update({"schedules": schedules})

    def run_now(self, sched: dict[str, Any]) -> None:
        action = sched.get("action", "command")
        name = sched.get("name", "Schedule")
        payload = str(sched.get("payload", "")).strip()
        self.mc.log(f"[SCHEDULE] Running '{name}' ({action})", source="panel")
        try:
            if action == "save":
                self.mc.send_command("save-all")
            elif action == "command" and payload:
                self.mc.send_command(payload)
            elif action == "restart":
                self.mc.stop(restart=True)
            elif action == "backup":
                meta = create_backup(self.server_dir, self.backups_dir, name=payload or name)
                backups = self.config.get("backups", [])
                backups.insert(0, meta)
                self.config.update({"backups": backups})
                self.mc.log(f"[SCHEDULE] Backup created: {meta['filename']}", source="panel")
        except Exception as exc:
            self.mc.log(f"[SCHEDULE] '{name}' failed: {exc}", source="error")
