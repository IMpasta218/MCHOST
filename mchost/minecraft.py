"""Minecraft server subprocess controller with live log streaming."""

from __future__ import annotations

import collections
import re
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .config import ConfigStore
from .downloaders import install_server_jar
from .files import resolve_safe_path
from .properties import write_properties

AIKAR_FLAGS = [
    "-XX:+UseG1GC",
    "-XX:+ParallelRefProcEnabled",
    "-XX:MaxGCPauseMillis=200",
    "-XX:+UnlockExperimentalVMOptions",
    "-XX:+DisableExplicitGC",
    "-XX:+AlwaysPreTouch",
    "-XX:G1NewSizePercent=30",
    "-XX:G1MaxNewSizePercent=40",
    "-XX:G1HeapRegionSize=8M",
    "-XX:G1ReservePercent=20",
    "-XX:G1HeapWastePercent=5",
    "-XX:G1MixedGCCountTarget=4",
    "-XX:InitiatingHeapOccupancyPercent=15",
    "-XX:G1MixedGCLiveThresholdPercent=90",
    "-XX:G1RSetUpdatingPauseTimePercent=5",
    "-XX:SurvivorRatio=32",
    "-XX:+PerfDisableSharedMem",
    "-XX:MaxTenuringThreshold=1",
]

JOIN_RE = re.compile(r"\]:\s+([A-Za-z0-9_]{3,16}) joined the game")
LEAVE_RE = re.compile(r"\]:\s+([A-Za-z0-9_]{3,16}) left the game")
DONE_RE = re.compile(r'Done \([\d.]+s\)! For help, type "help"')
VERSION_LINE_RE = re.compile(r"Starting minecraft server version\s+([0-9A-Za-z._-]+)")


class MinecraftManager:
    """Manages one Minecraft server instance inside server_dir."""

    def __init__(
        self,
        server_dir: Path,
        config: ConfigStore,
        emit: Callable[[str, Any], None],
    ) -> None:
        self.server_dir = server_dir
        self.config = config
        self.emit = emit

        self._lock = threading.RLock()
        self._proc: subprocess.Popen[str] | None = None
        self._state = "offline"  # offline | installing | starting | online | stopping | crashed
        self._started_at: float | None = None
        self._intentional_stop = False
        self._pending_restart = False
        self._crash_times: list[float] = []
        self._players: set[str] = set()
        self._detected_version = ""
        self._logs: collections.deque[dict[str, Any]] = collections.deque(maxlen=1200)
        self._seq = 0

    def get_state(self) -> dict[str, Any]:
        with self._lock:
            jar_name = self.config.get("jarFile", "server.jar")
            jar_exists = False
            try:
                jar_exists = resolve_safe_path(self.server_dir, jar_name).is_file()
            except Exception:
                jar_exists = False
            uptime = int(time.time() - self._started_at) if self._started_at and self._state in ("starting", "online", "stopping") else 0
            return {
                "state": self._state,
                "jarInstalled": jar_exists,
                "jarFile": jar_name,
                "uptimeSeconds": max(0, uptime),
                "players": sorted(self._players),
                "playerCount": len(self._players),
                "detectedVersion": self._detected_version or self.config.get("version", ""),
                "pid": self._proc.pid if self._proc and self._proc.poll() is None else None,
            }

    def get_logs(self, limit: int = 300) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._logs)
            return items[-limit:]

    def clear_logs(self) -> None:
        with self._lock:
            self._logs.clear()
        self.emit("console_clear", {})

    def log(self, line: str, source: str = "panel") -> None:
        with self._lock:
            self._seq += 1
            entry = {
                "id": self._seq,
                "ts": int(time.time() * 1000),
                "line": line.rstrip("\r\n"),
                "source": source,
            }
            self._logs.append(entry)
        self.emit("console", entry)

    def _set_state(self, state: str) -> None:
        with self._lock:
            if self._state == state:
                return
            self._state = state
        self.emit("status", self.get_state())

    def build_startup_command(self) -> list[str]:
        cfg = self.config.get_all()
        max_mb = max(512, int(cfg.get("memoryMb", 2048)))
        min_mb = max(256, min(max_mb, int(cfg.get("minMemoryMb", max_mb // 2))))
        jar_file = str(cfg.get("jarFile", "server.jar")).strip() or "server.jar"
        cmd = ["java", f"-Xms{min_mb}M", f"-Xmx{max_mb}M"]
        if cfg.get("useAikarFlags", True):
            cmd.extend(AIKAR_FLAGS)
        custom = str(cfg.get("customJvmFlags", "")).strip()
        if custom:
            # Split safely without shell interpretation; allow simple JVM flags
            for token in custom.split():
                if token.startswith("-") and all(c not in token for c in (";", "&", "|", "`", "$")):
                    cmd.append(token)
        cmd.extend(["-jar", jar_file, "nogui"])
        return cmd

    def _write_eula(self) -> None:
        self.server_dir.mkdir(parents=True, exist_ok=True)
        eula_path = self.server_dir / "eula.txt"
        eula_path.write_text(
            "# Accepted via MCHOST panel (https://aka.ms/MinecraftEULA)\neula=true\n",
            encoding="utf-8",
        )

    def start(self) -> dict[str, Any]:
        with self._lock:
            if self._state in ("starting", "online", "stopping", "installing"):
                raise RuntimeError(f"Server is currently {self._state}")
            if not self.config.get("eulaAccepted", False):
                raise RuntimeError("You must accept the Minecraft EULA before starting the server")
            jar_name = self.config.get("jarFile", "server.jar")
            jar_path = resolve_safe_path(self.server_dir, jar_name)
            if not jar_path.is_file():
                raise RuntimeError(f"Server JAR '{jar_name}' not found — install a server first")

            self._write_eula()
            cmd = self.build_startup_command()
            self._intentional_stop = False
            self._pending_restart = False
            self._players.clear()
            self._started_at = time.time()
            self._set_state("starting")

        self.log(f"[MCHOST] Starting server: {' '.join(cmd)}", source="panel")
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(self.server_dir),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                shell=False,
            )
        except OSError as exc:
            self._started_at = None
            self._set_state("offline")
            self.log(f"[MCHOST] Failed to launch Java: {exc}", source="error")
            raise RuntimeError(f"Failed to launch Java: {exc}") from exc

        with self._lock:
            self._proc = proc
        self.emit("status", self.get_state())

        t = threading.Thread(target=self._watch_process, args=(proc,), daemon=True)
        t.start()
        return self.get_state()

    def _watch_process(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = raw_line.rstrip("\r\n")
            if not line:
                continue
            self.log(line, source="server")
            v_match = VERSION_LINE_RE.search(line)
            if v_match:
                with self._lock:
                    self._detected_version = v_match.group(1)
            if DONE_RE.search(line):
                self._set_state("online")
            j_match = JOIN_RE.search(line)
            if j_match:
                with self._lock:
                    self._players.add(j_match.group(1))
                self.emit("status", self.get_state())
            l_match = LEAVE_RE.search(line)
            if l_match:
                with self._lock:
                    self._players.discard(l_match.group(1))
                self.emit("status", self.get_state())

        rc = proc.wait()
        with self._lock:
            self._proc = None
            self._started_at = None
            self._players.clear()
            intentional = self._intentional_stop
            pending_restart = self._pending_restart
            self._pending_restart = False
            self._intentional_stop = False

        if pending_restart:
            self.log("[MCHOST] Server stopped. Restarting...", source="panel")
            self._set_state("offline")
            try:
                self.start()
            except RuntimeError as exc:
                self.log(f"[MCHOST] Restart failed: {exc}", source="error")
            return

        if intentional or rc == 0:
            self.log(f"[MCHOST] Server marked as offline (exit code {rc}).", source="panel")
            self._set_state("offline")
            return

        self.log(f"[MCHOST] Server exited unexpectedly (exit code {rc}).", source="error")
        self._set_state("crashed")

        if self.config.get("autoRestart", False):
            now = time.time()
            with self._lock:
                self._crash_times = [t for t in self._crash_times if now - t < 120]
                self._crash_times.append(now)
                count = len(self._crash_times)
            if count <= 3:
                self.log(f"[MCHOST] Auto-restart triggered ({count}/3 within 2 minutes)...", source="panel")
                time.sleep(3)
                try:
                    self.start()
                except RuntimeError as exc:
                    self.log(f"[MCHOST] Auto-restart failed: {exc}", source="error")
            else:
                self.log("[MCHOST] Auto-restart paused after repeated crashes.", source="error")

    def send_command(self, command: str) -> None:
        cmd = command.strip()
        if not cmd:
            return
        with self._lock:
            proc = self._proc
            if not proc or proc.poll() is not None or proc.stdin is None:
                raise RuntimeError("Server is not running")
            self.log(f"> {cmd}", source="input")
            proc.stdin.write(cmd + "\n")
            proc.stdin.flush()

    def stop(self, restart: bool = False) -> dict[str, Any]:
        with self._lock:
            proc = self._proc
            if not proc or proc.poll() is not None:
                self._set_state("offline")
                return self.get_state()
            self._intentional_stop = True
            self._pending_restart = restart
            self._set_state("stopping")
        self.log("[MCHOST] Sending graceful 'stop' command...", source="panel")
        try:
            if proc.stdin:
                proc.stdin.write("stop\n")
                proc.stdin.flush()
        except OSError:
            pass

        def _force_if_stuck() -> None:
            try:
                proc.wait(timeout=25)
            except subprocess.TimeoutExpired:
                if proc.poll() is None:
                    self.log("[MCHOST] Server did not stop in 25s — sending SIGTERM...", source="error")
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        if proc.poll() is None:
                            proc.kill()

        threading.Thread(target=_force_if_stuck, daemon=True).start()
        return self.get_state()

    def kill(self) -> dict[str, Any]:
        with self._lock:
            proc = self._proc
            self._intentional_stop = True
            self._pending_restart = False
            if not proc or proc.poll() is not None:
                self._set_state("offline")
                return self.get_state()
        self.log("[MCHOST] Force killing server process (SIGKILL)...", source="error")
        try:
            proc.send_signal(signal.SIGKILL)
        except OSError:
            pass
        return self.get_state()

    def install_async(
        self,
        software: str,
        version: str,
        memory_mb: int | None = None,
        eula_accepted: bool = True,
    ) -> dict[str, Any]:
        with self._lock:
            if self._state in ("starting", "online", "stopping"):
                raise RuntimeError("Stop the server before installing or changing software")
            if self._state == "installing":
                raise RuntimeError("An installation is already in progress")
            if not eula_accepted:
                raise RuntimeError("You must accept the Minecraft EULA to install")
            self._set_state("installing")

        jar_name = self.config.get("jarFile", "server.jar") or "server.jar"
        dest_path = resolve_safe_path(self.server_dir, jar_name)

        def _run() -> None:
            try:
                def on_progress(done: int, total: int, msg: str) -> None:
                    self.log(f"[INSTALL] {msg}", source="panel")
                    self.emit("install", {"status": "running", "downloaded": done, "total": total, "message": msg})

                result = install_server_jar(software, version, dest_path, progress_cb=on_progress)
                patch: dict[str, Any] = {
                    "software": result["software"],
                    "version": result["version"],
                    "jarFile": result["jarFile"],
                    "eulaAccepted": True,
                }
                if memory_mb is not None:
                    m = max(512, int(memory_mb))
                    patch["memoryMb"] = m
                    patch["minMemoryMb"] = max(512, m // 2)
                self.config.update(patch)
                self._write_eula()
                if not (self.server_dir / "server.properties").exists():
                    write_properties(self.server_dir, {"server-port": str(self.config.get("port", 25565))})
                size_mb = result["size"] / (1024 * 1024)
                self.log(f"[INSTALL] Installed {result['label']} ({size_mb:.1f} MiB) -> {result['jarFile']}", source="panel")
                self.emit("install", {"status": "done", "result": result})
                self._set_state("offline")
            except Exception as exc:
                self.log(f"[INSTALL] Failed: {exc}", source="error")
                self.emit("install", {"status": "error", "message": str(exc)})
                self._set_state("offline")

        threading.Thread(target=_run, daemon=True).start()
        return self.get_state()

    def shutdown(self) -> None:
        with self._lock:
            proc = self._proc
        if proc and proc.poll() is None:
            self.stop(restart=False)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
