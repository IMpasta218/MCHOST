"""Configuration persistence, paths, and authentication helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
PUBLIC_DIR = ROOT_DIR / "public"
DATA_DIR = Path(os.environ.get("MCHOST_DATA_DIR", str(ROOT_DIR / ".panel-data"))).resolve()
SERVER_DIR = Path(os.environ.get("MCHOST_SERVER_DIR", str(ROOT_DIR / "server-data"))).resolve()
BACKUPS_DIR = DATA_DIR / "backups"
BIN_DIR = DATA_DIR / "bin"
BUILDTOOLS_DIR = DATA_DIR / "buildtools"
TMP_DIR = DATA_DIR / "tmp"
ADMIN_PASSWORD_FILE = DATA_DIR / "ADMIN_PASSWORD.txt"
CONFIG_FILE = DATA_DIR / "config.json"
SECRET_FILE = DATA_DIR / "secret.key"


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SERVER_DIR.mkdir(parents=True, exist_ok=True)
    BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    BUILDTOOLS_DIR.mkdir(parents=True, exist_ok=True)
    TMP_DIR.mkdir(parents=True, exist_ok=True)


def _detect_default_memory_mb() -> int:
    """Choose a safe default heap size leaving room for OS and panel."""
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    kb = int(line.split()[1])
                    total_mb = kb // 1024
                    if total_mb >= 14000:
                        return 8192
                    if total_mb >= 7000:
                        return 4096
                    if total_mb >= 3500:
                        return 2048
                    return max(512, total_mb // 2)
    except OSError:
        pass
    return 2048


DEFAULT_CONFIG: dict[str, Any] = {
    "serverName": "mc-codespace-01",
    "description": "GitHub Codespaces Minecraft Server",
    "software": "paper",
    "version": "",
    "loaderVersion": "",
    "launchMode": "jar",
    "argsFile": "",
    "jarFile": "server.jar",
    "memoryMb": 2048,
    "minMemoryMb": 1024,
    "useAikarFlags": True,
    "customJvmFlags": "",
    "autoRestart": False,
    "autoStartOnBoot": False,
    "eulaAccepted": False,
    "port": 25565,
    "passwordHash": "",
    "curseforgeApiKey": "",
    "githubBackupRepo": "",
    "githubBackupToken": "",
    "installedModpack": None,
    "schedules": [
        {
            "id": "default-save",
            "name": "Auto-save world",
            "enabled": False,
            "intervalMinutes": 30,
            "action": "save",
            "payload": "",
            "lastRun": None,
            "onlyWhenOnline": True,
        }
    ],
    "backups": [],
}


def hash_password(password: str, salt: bytes | None = None) -> str:
    if salt is None:
        salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
    return base64.b64encode(salt).decode("ascii") + "$" + base64.b64encode(dk).decode("ascii")


def verify_password(password: str, stored: str) -> bool:
    if not stored or "$" not in stored:
        return False
    try:
        salt_b64, dk_b64 = stored.split("$", 1)
        salt = base64.b64decode(salt_b64.encode("ascii"))
        expected = base64.b64decode(dk_b64.encode("ascii"))
    except (ValueError, TypeError):
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
    return hmac.compare_digest(candidate, expected)


class ConfigStore:
    """Thread-safe JSON config store with atomic writes."""

    def __init__(self, path: Path = CONFIG_FILE) -> None:
        self.path = path
        self._lock = threading.RLock()
        self._data: dict[str, Any] = {}
        self._secret: bytes = b""
        ensure_dirs()
        self._load_secret()
        self._load()

    def _load_secret(self) -> None:
        if SECRET_FILE.exists():
            raw = SECRET_FILE.read_bytes().strip()
            if len(raw) >= 32:
                self._secret = raw
                return
        self._secret = secrets.token_hex(32).encode("ascii")
        SECRET_FILE.write_bytes(self._secret)
        try:
            os.chmod(SECRET_FILE, 0o600)
        except OSError:
            pass

    def _load(self) -> None:
        default_mem = _detect_default_memory_mb()
        merged = dict(DEFAULT_CONFIG)
        merged["memoryMb"] = default_mem
        merged["minMemoryMb"] = max(512, default_mem // 2)
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    merged.update(loaded)
            except (json.JSONDecodeError, OSError):
                pass
        env_pw = os.environ.get("MCHOST_PASSWORD", "")
        if env_pw:
            merged["passwordHash"] = hash_password(env_pw)
        elif not merged.get("passwordHash") and os.environ.get("CODESPACE_NAME"):
            # Port 8080 is forwarded publicly in Codespaces — protect it automatically on first boot
            generated = secrets.token_urlsafe(12)
            merged["passwordHash"] = hash_password(generated)
            try:
                ADMIN_PASSWORD_FILE.write_text(
                    f"{generated}\n",
                    encoding="utf-8",
                )
                os.chmod(ADMIN_PASSWORD_FILE, 0o600)
            except OSError:
                pass
        env_autostart = os.environ.get("MCHOST_AUTOSTART_MC", "").strip().lower()
        if env_autostart in ("1", "true", "yes"):
            merged["autoStartOnBoot"] = True
        env_cf = os.environ.get("CURSEFORGE_API_KEY", "").strip()
        if env_cf:
            merged["curseforgeApiKey"] = env_cf
        env_gh_repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
        if env_gh_repo and not merged.get("githubBackupRepo"):
            merged["githubBackupRepo"] = env_gh_repo
        env_gh_tok = os.environ.get("MCHOST_GITHUB_TOKEN", "").strip()
        if env_gh_tok:
            merged["githubBackupToken"] = env_gh_tok
        self._data = merged
        self._save_locked()

    def _save_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def get_all(self) -> dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._data))

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._data.get(key, default)

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._data.update(patch)
            self._save_locked()
            return json.loads(json.dumps(self._data))

    def public_config(self) -> dict[str, Any]:
        data = self.get_all()
        has_password = bool(data.pop("passwordHash", ""))
        cf_key = str(data.pop("curseforgeApiKey", "") or "")
        gh_tok = str(data.pop("githubBackupToken", "") or "") or os.environ.get("GITHUB_TOKEN", "")
        data["authEnabled"] = has_password
        data["curseforgeConfigured"] = bool(cf_key)
        data["githubBackupConfigured"] = bool(gh_tok)
        return data

    def get_github_backup_token(self) -> str:
        saved = str(self.get("githubBackupToken", "") or "").strip()
        return saved or os.environ.get("GITHUB_TOKEN", "").strip()

    def set_github_backup_settings(self, repo: str, token: str | None = None) -> None:
        patch: dict[str, Any] = {"githubBackupRepo": repo.strip()}
        if token is not None:
            patch["githubBackupToken"] = token.strip()
        self.update(patch)

    def get_curseforge_key(self) -> str:
        return str(self.get("curseforgeApiKey", "") or "").strip()

    def set_curseforge_key(self, key: str) -> None:
        self.update({"curseforgeApiKey": key.strip()})

    def auth_enabled(self) -> bool:
        return bool(self.get("passwordHash", ""))

    def verify_panel_password(self, password: str) -> bool:
        stored = self.get("passwordHash", "")
        if not stored:
            return True
        return verify_password(password, stored)

    def set_panel_password(self, password: str) -> None:
        if not password:
            self.update({"passwordHash": ""})
        else:
            self.update({"passwordHash": hash_password(password)})

    def create_session_token(self, ttl_seconds: int = 86400 * 7) -> str:
        exp = int(time.time()) + ttl_seconds
        nonce = secrets.token_hex(12)
        payload = f"{exp}.{nonce}"
        sig = hmac.new(self._secret, payload.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{payload}.{sig}"

    def verify_session_token(self, token: str) -> bool:
        if not token or token.count(".") != 2:
            return False
        exp_s, nonce, sig = token.split(".", 2)
        payload = f"{exp_s}.{nonce}"
        expected = hmac.new(self._secret, payload.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return False
        try:
            return int(exp_s) > int(time.time())
        except ValueError:
            return False
