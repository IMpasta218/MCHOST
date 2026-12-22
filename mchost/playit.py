"""Optional playit.gg tunnel helper for exposing TCP 25565 from GitHub Codespaces."""

from __future__ import annotations

import collections
import os
import platform
import re
import shutil
import stat
import subprocess
import threading
import urllib.request
from pathlib import Path
from typing import Any, Callable

CLAIM_RE = re.compile(r"(https://playit\.gg/claim/[A-Za-z0-9_-]+)")
ADDR_RE = re.compile(r"([a-zA-Z0-9-]+\.(?:gl\.)?(?:joinmc\.link|ply\.gg)(?::\d+)?)")
USER_AGENT = "MCHOST/1.0 (+https://github.com/IMpasta218/MCHOST)"


def _release_asset_name() -> str:
    machine = platform.machine().lower()
    if machine in ("aarch64", "arm64"):
        return "playit-linux-aarch64"
    return "playit-linux-amd64"


class PlayitManager:
    """Manages optional playit.gg tunnel agent subprocess."""

    def __init__(self, bin_dir: Path, emit: Callable[[str, Any], None]) -> None:
        self.bin_dir = bin_dir
        self.emit = emit
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[str] | None = None
        self._status = "stopped"  # stopped | installing | starting | running | error
        self._claim_url = ""
        self._public_address = ""
        self._logs: collections.deque[str] = collections.deque(maxlen=200)

    def _binary_path(self) -> Path | None:
        system_bin = shutil.which("playit")
        if system_bin:
            return Path(system_bin)
        local_bin = self.bin_dir / "playit"
        if local_bin.is_file():
            return local_bin
        return None

    def state(self) -> dict[str, Any]:
        with self._lock:
            binary = self._binary_path()
            return {
                "installed": binary is not None,
                "binaryPath": str(binary) if binary else "",
                "status": self._status,
                "claimUrl": self._claim_url,
                "publicAddress": self._public_address,
                "logs": list(self._logs)[-80:],
                "arch": platform.machine(),
            }

    def _append_log(self, line: str) -> None:
        text = line.rstrip("\r\n")
        if not text:
            return
        with self._lock:
            self._logs.append(text)
            c_match = CLAIM_RE.search(text)
            if c_match:
                self._claim_url = c_match.group(1)
            a_match = ADDR_RE.search(text)
            if a_match:
                self._public_address = a_match.group(1)
        self.emit("tunnel", self.state())

    def install_async(self) -> dict[str, Any]:
        with self._lock:
            if self._status == "installing":
                raise RuntimeError("playit.gg is already installing")
            self._status = "installing"
            self._logs.clear()
        self.emit("tunnel", self.state())

        def _download() -> None:
            asset = _release_asset_name()
            url = f"https://github.com/playit-cloud/playit-agent/releases/latest/download/{asset}"
            self.bin_dir.mkdir(parents=True, exist_ok=True)
            dest = self.bin_dir / "playit"
            tmp = self.bin_dir / "playit.tmp"
            self._append_log(f"[MCHOST] Downloading {asset} from GitHub Releases...")
            try:
                req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=120) as resp:
                    with open(tmp, "wb") as out:
                        shutil.copyfileobj(resp, out)
                os.replace(tmp, dest)
                mode = dest.stat().st_mode
                dest.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                with self._lock:
                    self._status = "stopped"
                self._append_log("[MCHOST] playit.gg installed successfully. Click 'Start Tunnel' to connect.")
            except Exception as exc:
                tmp.unlink(missing_ok=True)
                with self._lock:
                    self._status = "error"
                self._append_log(f"[MCHOST] Failed to install playit.gg: {exc}")

        threading.Thread(target=_download, daemon=True).start()
        return self.state()

    def start(self) -> dict[str, Any]:
        with self._lock:
            binary = self._binary_path()
            if not binary:
                raise RuntimeError("playit.gg is not installed yet")
            if self._proc and self._proc.poll() is None:
                return self.state()
            self._status = "starting"
            self._claim_url = ""
            self._public_address = ""
            self._logs.append("[MCHOST] Starting playit.gg agent...")
        self.emit("tunnel", self.state())

        try:
            proc = subprocess.Popen(
                [str(binary)],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                shell=False,
            )
        except OSError as exc:
            with self._lock:
                self._status = "error"
            self._append_log(f"[MCHOST] Failed to start playit.gg: {exc}")
            raise RuntimeError(f"Failed to start playit.gg: {exc}") from exc

        with self._lock:
            self._proc = proc
            self._status = "running"
        self.emit("tunnel", self.state())

        def _reader() -> None:
            assert proc.stdout is not None
            for line in proc.stdout:
                self._append_log(line)
            rc = proc.wait()
            with self._lock:
                self._proc = None
                if self._status != "stopped":
                    self._status = "stopped"
            self._append_log(f"[MCHOST] playit.gg stopped (exit code {rc}).")

        threading.Thread(target=_reader, daemon=True).start()
        return self.state()

    def stop(self) -> dict[str, Any]:
        with self._lock:
            proc = self._proc
            self._status = "stopped"
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        self.emit("tunnel", self.state())
        return self.state()

    def shutdown(self) -> None:
        self.stop()
