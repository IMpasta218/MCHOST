"""HTTP + SSE backend server for MCHOST."""

from __future__ import annotations

import hmac
import http.cookies
import http.server
import json
import mimetypes
import os
import queue
import secrets
import shutil
import signal
import sys
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

from .config import ADMIN_PASSWORD_FILE, BACKUPS_DIR, BIN_DIR, PUBLIC_DIR, SERVER_DIR, TMP_DIR, ConfigStore, ensure_dirs
from .content import (
    delete_addon,
    install_geyser_crossplay,
    install_modrinth_addon,
    install_world_archive,
    list_installed_content,
    search_modrinth_addons,
    target_subdir,
    toggle_addon,
)
from .downloaders import SOFTWARE_CATALOG, list_loader_versions, list_versions
from .github_backup import (
    delete_github_backup,
    download_github_backup,
    list_github_backups,
    upload_backup_to_github,
)
from .modpacks import (
    list_curseforge_versions,
    list_modrinth_versions,
    search_curseforge,
    search_modrinth,
)
from .files import (
    FileError,
    create_backup,
    delete_entry,
    list_directory,
    make_directory,
    read_text_file,
    rename_entry,
    reset_world_dirs,
    resolve_backup_file,
    resolve_safe_path,
    restore_backup,
    save_uploaded_stream,
    wipe_server_dir,
    write_text_file,
)
from .minecraft import MinecraftManager
from .playit import PlayitManager
from .properties import read_properties, write_properties, write_raw_properties
from .scheduler import Scheduler
from .system import SystemMonitor

SESSION_COOKIE = "mchost_session"
MAX_JSON_BYTES = 4 * 1024 * 1024

mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/svg+xml", ".svg")


class EventBus:
    """Thread-safe Server-Sent Events pub/sub broker."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: list[queue.Queue[tuple[str, Any] | None]] = []

    def subscribe(self) -> queue.Queue[tuple[str, Any] | None]:
        q: queue.Queue[tuple[str, Any] | None] = queue.Queue(maxsize=256)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[tuple[str, Any] | None]) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def publish(self, event: str, data: Any) -> None:
        with self._lock:
            subs = list(self._subscribers)
        for q in subs:
            try:
                q.put_nowait((event, data))
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait((event, data))
                except (queue.Empty, queue.Full):
                    pass

    def close_all(self) -> None:
        with self._lock:
            subs = list(self._subscribers)
            self._subscribers.clear()
        for q in subs:
            try:
                q.put_nowait(None)
            except queue.Full:
                pass


class PanelContext:
    def __init__(self) -> None:
        ensure_dirs()
        self.started_at = time.time()
        self.config = ConfigStore()
        self.bus = EventBus()
        self.monitor = SystemMonitor(SERVER_DIR)
        self.mc = MinecraftManager(SERVER_DIR, self.config, self.bus.publish)
        self.playit = PlayitManager(BIN_DIR, self.bus.publish)
        self.scheduler = Scheduler(self.config, self.mc, SERVER_DIR, BACKUPS_DIR)
        self._stats_stop = threading.Event()
        self._stats_thread = threading.Thread(target=self._stats_loop, daemon=True)
        self._sync_backups()
        self.mc.log("[MCHOST] Panel ready. Welcome to GitHub Codespaces Minecraft Hosting.", source="panel")

    def _sync_backups(self) -> None:
        """Keep backup metadata in sync with files present in backups dir."""
        existing_meta = {b["id"]: b for b in self.config.get("backups", []) if isinstance(b, dict) and "id" in b}
        synced: list[dict[str, Any]] = []
        if BACKUPS_DIR.exists():
            for fp in sorted(BACKUPS_DIR.glob("*.tar.gz"), key=lambda p: p.stat().st_mtime, reverse=True):
                bid = fp.name
                st = fp.stat()
                if bid in existing_meta:
                    item = existing_meta[bid]
                    item["size"] = st.st_size
                    synced.append(item)
                else:
                    synced.append(
                        {
                            "id": bid,
                            "name": bid.removesuffix(".tar.gz"),
                            "filename": bid,
                            "size": st.st_size,
                            "createdAt": int(st.st_mtime * 1000),
                        }
                    )
        self.config.update({"backups": synced})

    def _stats_loop(self) -> None:
        while not self._stats_stop.wait(2.0):
            snap = self.monitor.snapshot(self.started_at)
            snap["server"] = self.mc.get_state()
            self.bus.publish("stats", snap)

    def start_background(self) -> None:
        self._stats_thread.start()
        self.scheduler.start()
        if self.config.get("autoStartOnBoot", False):
            st = self.mc.get_state()
            if st.get("jarInstalled") and self.config.get("eulaAccepted", False):
                def _boot_mc() -> None:
                    time.sleep(1.0)
                    try:
                        self.mc.log("[MCHOST] Auto-start on boot enabled — launching Minecraft server...", source="panel")
                        self.mc.start()
                    except Exception as exc:
                        self.mc.log(f"[MCHOST] Auto-start failed: {exc}", source="error")

                threading.Thread(target=_boot_mc, daemon=True).start()

    def shutdown(self) -> None:
        self._stats_stop.set()
        self.scheduler.stop()
        self.playit.shutdown()
        self.mc.shutdown()
        self.bus.close_all()


class PanelHandler(http.server.BaseHTTPRequestHandler):
    ctx: PanelContext  # Set on subclass in create_server()
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        # Suppress noisy per-request access logs unless debugging
        if os.environ.get("MCHOST_DEBUG"):
            super().log_message(format, *args)

    def _security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: https://cdn.modrinth.com https://media.forgecdn.net https://avatars.githubusercontent.com; "
            "connect-src 'self'; font-src 'self' data:; object-src 'none'; base-uri 'self'",
        )

    def _send_json(
        self,
        payload: Any,
        status: int = 200,
        extra_headers: dict[str, str] | None = None,
        close: bool = False,
    ) -> None:
        # Never keep a connection alive after an error or unread POST/PUT body,
        # otherwise leftover bytes corrupt the next HTTP/1.1 request line.
        unread_body = (
            getattr(self, "command", "") in ("POST", "PUT")
            and int(self.headers.get("Content-Length") or "0") > 0
            and not getattr(self, "_body_consumed", False)
        )
        should_close = close or status >= 400 or unread_body
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self._security_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        if should_close:
            self.close_connection = True
            self.send_header("Connection", "close")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_error_json(self, message: str, status: int = 400) -> None:
        self._send_json({"error": message}, status=status, close=True)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or "0")
        if length > MAX_JSON_BYTES:
            raise FileError("Request body too large", 413)
        if length == 0:
            self._body_consumed = True
            return {}
        raw = self.rfile.read(length)
        self._body_consumed = True
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FileError("Invalid JSON request body", 400) from exc
        if not isinstance(data, dict):
            raise FileError("JSON body must be an object", 400)
        return data

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        origin_host = urllib.parse.urlparse(origin).netloc.lower()
        if not origin_host:
            return False
        candidates = []
        for hdr in ("X-Forwarded-Host", "X-Original-Host", "Host"):
            val = self.headers.get(hdr)
            if val:
                candidates.append(val.split(",")[0].strip().lower())
        cs_name = os.environ.get("CODESPACE_NAME", "").strip().lower()
        cs_domain = os.environ.get("GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN", "").strip().lower()
        if cs_name and cs_domain:
            port = os.environ.get("MCHOST_PORT", os.environ.get("PORT", "8080"))
            candidates.append(f"{cs_name}-{port}.{cs_domain}")
            if origin_host.startswith(f"{cs_name}-") and origin_host.endswith(f".{cs_domain}"):
                return True
        if not candidates:
            return True
        origin_base = origin_host.split(":")[0]
        return any(origin_host == c or origin_base == c.split(":")[0] for c in candidates)

    def _is_authenticated(self) -> bool:
        if not self.ctx.config.auth_enabled():
            return True
        raw_cookie = self.headers.get("Cookie", "")
        jar = http.cookies.SimpleCookie()
        try:
            jar.load(raw_cookie)
        except http.cookies.CookieError:
            return False
        morsel = jar.get(SESSION_COOKIE)
        if not morsel:
            return False
        return self.ctx.config.verify_session_token(morsel.value)

    def _require_auth(self) -> bool:
        if self._is_authenticated():
            return True
        self._send_error_json("Authentication required", 401)
        return False

    def _serve_static(self, path: str) -> None:
        clean = path.lstrip("/") or "index.html"
        if clean == "favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        try:
            target = resolve_safe_path(PUBLIC_DIR, clean)
        except FileError:
            self._send_error_json("Forbidden", 403)
            return
        if target.is_dir():
            target = target / "index.html"
        if not target.is_file():
            # SPA fallback for non-API routes
            if not clean.startswith("api/"):
                target = PUBLIC_DIR / "index.html"
            if not target.is_file():
                self._send_error_json("Not found", 404)
                return
        ctype, _ = mimetypes.guess_type(str(target))
        data = target.read_bytes()
        self.send_response(200)
        self._security_headers()
        self.send_header("Content-Type", f"{ctype or 'application/octet-stream'}")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _serve_file_download(self, file_path: Path, download_name: str) -> None:
        st = file_path.stat()
        safe_name = download_name.replace('"', "").replace("\n", "").replace("\r", "")
        self.send_response(200)
        self._security_headers()
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Disposition", f'attachment; filename="{safe_name}"')
        self.send_header("Content-Length", str(st.st_size))
        self.end_headers()
        with open(file_path, "rb") as fh:
            shutil.copyfileobj(fh, self.wfile, length=65536)

    def _handle_sse(self) -> None:
        if not self._require_auth():
            return
        self.close_connection = True
        self.send_response(200)
        self._security_headers()
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        try:
            # Flush reverse-proxy buffers immediately
            self.wfile.write(b":" + (b" " * 2048) + b"\n\n")
            self.wfile.flush()
        except OSError:
            return

        def send_event(event: str, data: Any) -> bool:
            try:
                blob = f"event: {event}\ndata: {json.dumps(data)}\n\n".encode("utf-8")
                self.wfile.write(blob)
                self.wfile.flush()
                return True
            except OSError:
                return False

        q = self.ctx.bus.subscribe()
        try:
            # Initial state snapshot
            if not send_event("status", self.ctx.mc.get_state()):
                return
            if not send_event("tunnel", self.ctx.playit.state()):
                return
            for entry in self.ctx.mc.get_logs(250):
                if not send_event("console", entry):
                    return
            snap = self.ctx.monitor.snapshot(self.ctx.started_at)
            snap["server"] = self.ctx.mc.get_state()
            if not send_event("stats", snap):
                return

            while True:
                try:
                    msg = q.get(timeout=15)
                except queue.Empty:
                    try:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                    except OSError:
                        break
                    continue
                if msg is None:
                    break
                ev, payload = msg
                if not send_event(ev, payload):
                    break
        finally:
            self.ctx.bus.unsubscribe(q)

    def do_HEAD(self) -> None:
        self.send_response(200)
        self._security_headers()
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        def qparam(key: str, default: str = "") -> str:
            vals = qs.get(key)
            return vals[0] if vals else default

        if path == "/api/health":
            self._send_json({"ok": True, "version": "1.0.0"})
            return

        if path == "/api/auth/status":
            self._send_json(
                {
                    "authEnabled": self.ctx.config.auth_enabled(),
                    "authenticated": self._is_authenticated(),
                }
            )
            return

        if not path.startswith("/api/"):
            self._serve_static(path)
            return

        if not self._require_auth():
            return

        try:
            if path == "/api/events":
                self._handle_sse()
                return

            if path == "/api/overview":
                snap = self.ctx.monitor.snapshot(self.ctx.started_at)
                self._send_json(
                    {
                        "config": self.ctx.config.public_config(),
                        "server": self.ctx.mc.get_state(),
                        "startupCommand": " ".join(self.ctx.mc.build_startup_command()),
                        "java": self.ctx.monitor.detect_java(),
                        "codespace": self.ctx.monitor.codespace_info(),
                        "stats": snap,
                        "tunnel": self.ctx.playit.state(),
                    }
                )
                return

            if path == "/api/console/logs":
                limit = min(1000, max(10, int(qparam("limit", "300"))))
                since = max(0, int(qparam("since", "0")))
                self._send_json(
                    {
                        "logs": self.ctx.mc.get_logs(limit=limit, since=since),
                        "server": self.ctx.mc.get_state(),
                    }
                )
                return

            if path == "/api/console/latest-log":
                log_file = SERVER_DIR / "logs" / "latest.log"
                content = ""
                exists = log_file.is_file()
                if exists:
                    raw = log_file.read_bytes()[-262144:]  # tail up to 256 KiB
                    content = "\n".join(raw.decode("utf-8", errors="replace").splitlines()[-500:])
                crashes_dir = SERVER_DIR / "crash-reports"
                crashes = []
                if crashes_dir.is_dir():
                    crashes = sorted(
                        [p.name for p in crashes_dir.glob("*.txt") if p.is_file()],
                        reverse=True,
                    )[:10]
                self._send_json({"exists": exists, "content": content, "crashReports": crashes})
                return

            if path == "/api/setup/catalog":
                self._send_json({"software": SOFTWARE_CATALOG})
                return

            if path == "/api/setup/versions":
                sw = qparam("software", "paper")
                self._send_json(list_versions(sw))
                return

            if path == "/api/setup/loaders":
                sw = qparam("software", "fabric")
                ver = qparam("version", "")
                self._send_json(list_loader_versions(sw, ver))
                return

            if path == "/api/modpacks/search":
                provider = qparam("provider", "modrinth").lower().strip()
                q = qparam("q", "")
                loader = qparam("loader", "")
                mc_ver = qparam("version", "")
                sort = qparam("sort", "downloads")
                if provider == "modrinth":
                    self._send_json(search_modrinth(query=q, loader=loader, mc_version=mc_ver, sort=sort))
                elif provider == "curseforge":
                    self._send_json(
                        search_curseforge(
                            api_key=self.ctx.config.get_curseforge_key(),
                            query=q,
                            loader=loader,
                            mc_version=mc_ver,
                            sort=sort,
                        )
                    )
                else:
                    raise ValueError(f"Unknown modpack provider: {provider}")
                return

            if path == "/api/modpacks/versions":
                provider = qparam("provider", "modrinth").lower().strip()
                pid = qparam("id", "")
                if provider == "modrinth":
                    self._send_json(list_modrinth_versions(pid))
                elif provider == "curseforge":
                    self._send_json(list_curseforge_versions(self.ctx.config.get_curseforge_key(), pid))
                else:
                    raise ValueError(f"Unknown modpack provider: {provider}")
                return

            if path == "/api/files":
                rel = qparam("path", "")
                self._send_json(list_directory(SERVER_DIR, rel))
                return

            if path == "/api/files/read":
                rel = qparam("path", "")
                self._send_json(read_text_file(SERVER_DIR, rel))
                return

            if path == "/api/files/download":
                rel = qparam("path", "")
                target = resolve_safe_path(SERVER_DIR, rel, must_exist=True)
                if not target.is_file():
                    raise FileError("Cannot download a directory", 400)
                self._serve_file_download(target, target.name)
                return

            if path == "/api/properties":
                self._send_json(read_properties(SERVER_DIR))
                return

            if path == "/api/content":
                self._send_json(list_installed_content(SERVER_DIR))
                return

            if path == "/api/content/search":
                pt = qparam("type", "mod")
                q = qparam("q", "")
                loader = qparam("loader", "")
                mc_ver = qparam("version", "")
                self._send_json(search_modrinth_addons(project_type=pt, query=q, loader=loader, mc_version=mc_ver))
                return

            if path == "/api/backups":
                self.ctx._sync_backups()
                self._send_json({"backups": self.ctx.config.get("backups", [])})
                return

            if path == "/api/backups/github":
                repo = qparam("repo", "") or str(self.ctx.config.get("githubBackupRepo", "") or "")
                tok = self.ctx.config.get_github_backup_token()
                if not repo:
                    self._send_json({"repo": "", "repoInfo": None, "backups": [], "needsRepo": True})
                    return
                self._send_json(list_github_backups(repo, tok))
                return

            if path == "/api/backups/download":
                bid = qparam("id", "")
                bp = resolve_backup_file(BACKUPS_DIR, bid)
                self._serve_file_download(bp, bp.name)
                return

            if path == "/api/schedules":
                self._send_json({"schedules": self.ctx.config.get("schedules", [])})
                return

            if path == "/api/tunnel":
                self._send_json(self.ctx.playit.state())
                return

            self._send_error_json("API endpoint not found", 404)
        except FileError as exc:
            self._send_error_json(str(exc), exc.status)
        except (ValueError, RuntimeError) as exc:
            self._send_error_json(str(exc), 400)
        except Exception as exc:
            self._send_error_json(f"Internal error: {exc}", 500)

    def do_POST(self) -> None:
        self._body_consumed = False
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if not self._origin_ok():
            self._send_error_json("Cross-origin request blocked", 403)
            return

        if path == "/api/auth/login":
            try:
                body = self._read_json()
                pw = str(body.get("password", ""))
                if not self.ctx.config.verify_panel_password(pw):
                    self._send_error_json("Invalid password", 401)
                    return
                token = self.ctx.config.create_session_token()
                cookie = f"{SESSION_COOKIE}={token}; HttpOnly; SameSite=Lax; Path=/; Max-Age=604800"
                self._send_json({"ok": True}, extra_headers={"Set-Cookie": cookie})
            except FileError as exc:
                self._send_error_json(str(exc), exc.status)
            return

        if path == "/api/auth/logout":
            try:
                self._read_json()
            except FileError:
                pass
            cookie = f"{SESSION_COOKIE}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0"
            self._send_json({"ok": True}, extra_headers={"Set-Cookie": cookie})
            return

        if not self._require_auth():
            return

        try:
            body = self._read_json()

            if path == "/api/power":
                action = str(body.get("action", "")).lower().strip()
                if action == "start":
                    state = self.ctx.mc.start()
                elif action == "stop":
                    state = self.ctx.mc.stop(restart=False)
                elif action == "restart":
                    cur = self.ctx.mc.get_state()["state"]
                    if cur in ("offline", "crashed"):
                        state = self.ctx.mc.start()
                    else:
                        state = self.ctx.mc.stop(restart=True)
                elif action == "kill":
                    state = self.ctx.mc.kill()
                else:
                    raise ValueError(f"Unknown power action: {action}")
                self._send_json({"server": state})
                return

            if path == "/api/console/command":
                cmd = str(body.get("command", ""))
                self.ctx.mc.send_command(cmd)
                self._send_json({"ok": True})
                return

            if path == "/api/console/clear":
                self.ctx.mc.clear_logs()
                self._send_json({"ok": True})
                return

            if path == "/api/setup/install":
                sw = str(body.get("software", "paper"))
                ver = str(body.get("version", "")).strip()
                loader_ver = str(body.get("loaderVersion", "")).strip()
                mem = body.get("memoryMb")
                eula = bool(body.get("eulaAccepted", False))
                wipe_first = bool(body.get("wipeFirst", False))
                backup_first = bool(body.get("backupFirst", False))
                state = self.ctx.mc.install_async(
                    software=sw,
                    version=ver,
                    loader_version=loader_ver,
                    memory_mb=int(mem) if mem is not None else None,
                    eula_accepted=eula,
                    wipe_first=wipe_first,
                    backup_first=backup_first,
                )
                self._send_json({"server": state}, status=202)
                return

            if path == "/api/settings/github-backup":
                repo = str(body.get("repo", "")).strip()
                tok_raw = body.get("token")
                tok = str(tok_raw).strip() if tok_raw is not None and str(tok_raw).strip() != "__KEEP__" else None
                self.ctx.config.set_github_backup_settings(repo, tok)
                self._send_json({"config": self.ctx.config.public_config()})
                return

            if path == "/api/backups/github/upload":
                repo = str(body.get("repo", "")).strip() or str(self.ctx.config.get("githubBackupRepo", "") or "")
                tok = self.ctx.config.get_github_backup_token()
                if not repo:
                    raise ValueError("Set a GitHub backup repository (owner/repo) first")
                bid = str(body.get("id", "")).strip()
                label = str(body.get("name", "")).strip()
                if not bid:
                    meta = create_backup(SERVER_DIR, BACKUPS_DIR, name=label or "github-backup")
                    backups = self.ctx.config.get("backups", [])
                    backups.insert(0, meta)
                    self.ctx.config.update({"backups": backups})
                    bid = meta["id"]
                    label = label or meta["name"]
                bp = resolve_backup_file(BACKUPS_DIR, bid)
                res = upload_backup_to_github(repo, tok, bp, label=label)
                self.ctx.mc.log(f"[GITHUB BACKUP] Uploaded {res['filename']} to {repo} ({res['tag']})", source="panel")
                self._send_json({"uploaded": res, "localBackupId": bid})
                return

            if path == "/api/backups/github/download":
                repo = str(body.get("repo", "")).strip() or str(self.ctx.config.get("githubBackupRepo", "") or "")
                tok = self.ctx.config.get_github_backup_token()
                asset_id = int(body.get("assetId", 0))
                filename = str(body.get("filename", "")).strip()
                restore_now = bool(body.get("restore", False))
                if restore_now and self.ctx.mc.get_state()["state"] not in ("offline", "crashed"):
                    raise RuntimeError("Stop the server before restoring a backup")
                meta = download_github_backup(repo, tok, asset_id, filename, BACKUPS_DIR)
                self.ctx._sync_backups()
                if restore_now:
                    restore_backup(SERVER_DIR, BACKUPS_DIR, meta["id"])
                    self.ctx.mc.log(f"[GITHUB BACKUP] Downloaded & restored {meta['filename']}", source="panel")
                else:
                    self.ctx.mc.log(f"[GITHUB BACKUP] Downloaded {meta['filename']} to local backups", source="panel")
                self._send_json({"backup": meta, "restored": restore_now, "backups": self.ctx.config.get("backups", [])})
                return

            if path == "/api/backups/github/delete":
                repo = str(body.get("repo", "")).strip() or str(self.ctx.config.get("githubBackupRepo", "") or "")
                tok = self.ctx.config.get_github_backup_token()
                release_id = int(body.get("releaseId", 0))
                delete_github_backup(repo, tok, release_id)
                self.ctx.mc.log(f"[GITHUB BACKUP] Deleted release #{release_id} from {repo}", source="panel")
                self._send_json({"ok": True})
                return

            if path == "/api/modpacks/install":
                provider = str(body.get("provider", "modrinth")).lower().strip()
                pid = str(body.get("projectId", "")).strip()
                vid = str(body.get("versionId", "")).strip()
                mem = body.get("memoryMb")
                eula = bool(body.get("eulaAccepted", False))
                if not vid:
                    raise ValueError("Version ID is required")
                state = self.ctx.mc.install_modpack_async(
                    provider=provider,
                    project_id=pid,
                    version_id=vid,
                    memory_mb=int(mem) if mem is not None else None,
                    eula_accepted=eula,
                )
                self._send_json({"server": state}, status=202)
                return

            if path == "/api/settings/curseforge-key":
                key = str(body.get("apiKey", "")).strip()
                self.ctx.config.set_curseforge_key(key)
                self._send_json({"curseforgeConfigured": bool(key)})
                return

            if path == "/api/startup":
                patch: dict[str, Any] = {}
                if "serverName" in body:
                    patch["serverName"] = str(body["serverName"]).strip()[:64] or "mc-codespace-01"
                if "description" in body:
                    patch["description"] = str(body["description"]).strip()[:140]
                if "jarFile" in body:
                    jf = str(body["jarFile"]).strip()
                    if not jf or "/" in jf or "\\" in jf or ".." in jf:
                        raise ValueError("Invalid JAR filename")
                    patch["jarFile"] = jf
                if "memoryMb" in body:
                    mem = int(body["memoryMb"])
                    if mem < 512 or mem > 65536:
                        raise ValueError("Memory must be between 512 and 65536 MB")
                    patch["memoryMb"] = mem
                if "minMemoryMb" in body:
                    mm = int(body["minMemoryMb"])
                    if mm < 256 or mm > 65536:
                        raise ValueError("Min memory must be between 256 and 65536 MB")
                    patch["minMemoryMb"] = mm
                if "useAikarFlags" in body:
                    patch["useAikarFlags"] = bool(body["useAikarFlags"])
                if "customJvmFlags" in body:
                    patch["customJvmFlags"] = str(body["customJvmFlags"]).strip()[:400]
                if "autoRestart" in body:
                    patch["autoRestart"] = bool(body["autoRestart"])
                if "autoStartOnBoot" in body:
                    patch["autoStartOnBoot"] = bool(body["autoStartOnBoot"])
                if "eulaAccepted" in body:
                    patch["eulaAccepted"] = bool(body["eulaAccepted"])
                if "port" in body:
                    p = int(body["port"])
                    if p < 1024 or p > 65535:
                        raise ValueError("Port must be between 1024 and 65535")
                    patch["port"] = p
                    write_properties(SERVER_DIR, {"server-port": str(p)})
                if patch.get("minMemoryMb") and patch.get("memoryMb") and patch["minMemoryMb"] > patch["memoryMb"]:
                    patch["minMemoryMb"] = patch["memoryMb"]
                self.ctx.config.update(patch)
                self._send_json(
                    {
                        "config": self.ctx.config.public_config(),
                        "startupCommand": " ".join(self.ctx.mc.build_startup_command()),
                    }
                )
                return

            if path == "/api/settings/password":
                current = str(body.get("currentPassword", ""))
                new_pw = str(body.get("newPassword", ""))
                if self.ctx.config.auth_enabled() and not self.ctx.config.verify_panel_password(current):
                    self._send_error_json("Current password is incorrect", 403)
                    return
                if new_pw and len(new_pw) < 6:
                    raise ValueError("Password must be at least 6 characters (or empty to disable)")
                self.ctx.config.set_panel_password(new_pw)
                headers: dict[str, str] = {}
                if new_pw:
                    token = self.ctx.config.create_session_token()
                    headers["Set-Cookie"] = f"{SESSION_COOKIE}={token}; HttpOnly; SameSite=Lax; Path=/; Max-Age=604800"
                self._send_json({"authEnabled": bool(new_pw)}, extra_headers=headers)
                return

            if path == "/api/files/write":
                rel = str(body.get("path", ""))
                content = str(body.get("content", ""))
                self._send_json(write_text_file(SERVER_DIR, rel, content))
                return

            if path == "/api/files/mkdir":
                rel = str(body.get("path", ""))
                self._send_json(make_directory(SERVER_DIR, rel))
                return

            if path == "/api/files/rename":
                src = str(body.get("from", ""))
                dest = str(body.get("to", ""))
                self._send_json(rename_entry(SERVER_DIR, src, dest))
                return

            if path == "/api/files/delete":
                rel = str(body.get("path", ""))
                delete_entry(SERVER_DIR, rel)
                self._send_json({"ok": True})
                return

            if path == "/api/properties":
                if "raw" in body:
                    res = write_raw_properties(SERVER_DIR, str(body["raw"]))
                elif isinstance(body.get("properties"), dict):
                    res = write_properties(SERVER_DIR, body["properties"])
                    if "server-port" in body["properties"]:
                        try:
                            p = int(body["properties"]["server-port"])
                            if 1024 <= p <= 65535:
                                self.ctx.config.update({"port": p})
                        except ValueError:
                            pass
                else:
                    raise ValueError("Provide 'properties' or 'raw'")
                self._send_json(res)
                return

            if path == "/api/content/install":
                pid = str(body.get("projectId", "")).strip()
                kind = str(body.get("kind", "mod")).strip().lower()
                mc_ver = str(body.get("version", "")).strip()
                loader = str(body.get("loader", "")).strip()
                res = install_modrinth_addon(pid, kind, SERVER_DIR, mc_version=mc_ver, loader=loader)
                self.ctx.mc.log(f"[CONTENT] Installed {res['kind']}: {res['filename']} ({res['destination']})", source="panel")
                self._send_json({"installed": res, "content": list_installed_content(SERVER_DIR)})
                return

            if path == "/api/content/geyser":
                sw = str(body.get("platform", "")).strip() or str(self.ctx.config.get("software", "paper"))
                include_fg = bool(body.get("includeFloodgate", True))
                res = install_geyser_crossplay(SERVER_DIR, software=sw, include_floodgate=include_fg)
                self.ctx.mc.log(
                    f"[GEYSER] Installed {', '.join(res['installed'])} into {res['folder']}/ (Bedrock UDP port 19132)",
                    source="panel",
                )
                self._send_json({"geyser": res, "content": list_installed_content(SERVER_DIR)})
                return

            if path == "/api/content/toggle":
                kind = str(body.get("kind", "mod")).strip().lower()
                filename = str(body.get("filename", "")).strip()
                res = toggle_addon(SERVER_DIR, kind, filename)
                self._send_json({"toggled": res, "content": list_installed_content(SERVER_DIR)})
                return

            if path == "/api/content/delete":
                kind = str(body.get("kind", "mod")).strip().lower()
                filename = str(body.get("filename", "")).strip()
                delete_addon(SERVER_DIR, kind, filename)
                self.ctx.mc.log(f"[CONTENT] Deleted {kind}: {filename}", source="panel")
                self._send_json({"content": list_installed_content(SERVER_DIR)})
                return

            if path == "/api/backups/create":
                name = str(body.get("name", ""))
                meta = create_backup(SERVER_DIR, BACKUPS_DIR, name=name)
                backups = self.ctx.config.get("backups", [])
                backups.insert(0, meta)
                self.ctx.config.update({"backups": backups})
                self.ctx.mc.log(f"[BACKUP] Created {meta['filename']} ({meta['size'] / 1048576:.1f} MiB)", source="panel")
                self._send_json({"backup": meta, "backups": backups})
                return

            if path == "/api/backups/restore":
                if self.ctx.mc.get_state()["state"] not in ("offline", "crashed"):
                    raise RuntimeError("Stop the server before restoring a backup")
                bid = str(body.get("id", ""))
                restore_backup(SERVER_DIR, BACKUPS_DIR, bid)
                self.ctx.mc.log(f"[BACKUP] Restored backup {bid}", source="panel")
                self._send_json({"ok": True})
                return

            if path == "/api/backups/delete":
                bid = str(body.get("id", ""))
                bp = resolve_backup_file(BACKUPS_DIR, bid)
                bp.unlink()
                backups = [b for b in self.ctx.config.get("backups", []) if b.get("id") != bid]
                self.ctx.config.update({"backups": backups})
                self._send_json({"backups": backups})
                return

            if path == "/api/schedules":
                name = str(body.get("name", "")).strip() or "New Schedule"
                interval = max(1, min(10080, int(body.get("intervalMinutes", 30))))
                action = str(body.get("action", "command")).strip()
                if action not in ("save", "command", "backup", "restart"):
                    raise ValueError("Invalid schedule action")
                sched = {
                    "id": secrets.token_hex(6),
                    "name": name[:64],
                    "enabled": bool(body.get("enabled", True)),
                    "intervalMinutes": interval,
                    "action": action,
                    "payload": str(body.get("payload", "")).strip()[:200],
                    "lastRun": None,
                    "onlyWhenOnline": bool(body.get("onlyWhenOnline", action != "backup")),
                }
                schedules = self.ctx.config.get("schedules", [])
                schedules.append(sched)
                self.ctx.config.update({"schedules": schedules})
                self._send_json({"schedule": sched, "schedules": schedules})
                return

            if path == "/api/schedules/toggle":
                sid = str(body.get("id", ""))
                schedules = self.ctx.config.get("schedules", [])
                found = False
                for s in schedules:
                    if s.get("id") == sid:
                        s["enabled"] = bool(body.get("enabled", not s.get("enabled")))
                        found = True
                        break
                if not found:
                    raise FileError("Schedule not found", 404)
                self.ctx.config.update({"schedules": schedules})
                self._send_json({"schedules": schedules})
                return

            if path == "/api/schedules/run":
                sid = str(body.get("id", ""))
                schedules = self.ctx.config.get("schedules", [])
                target = next((s for s in schedules if s.get("id") == sid), None)
                if not target:
                    raise FileError("Schedule not found", 404)
                target["lastRun"] = int(time.time() * 1000)
                self.ctx.config.update({"schedules": schedules})
                threading.Thread(target=self.ctx.scheduler.run_now, args=(target,), daemon=True).start()
                self._send_json({"ok": True, "schedules": schedules})
                return

            if path == "/api/schedules/delete":
                sid = str(body.get("id", ""))
                schedules = [s for s in self.ctx.config.get("schedules", []) if s.get("id") != sid]
                self.ctx.config.update({"schedules": schedules})
                self._send_json({"schedules": schedules})
                return

            if path == "/api/tunnel/install":
                self._send_json(self.ctx.playit.install_async(), status=202)
                return

            if path == "/api/tunnel/start":
                self._send_json(self.ctx.playit.start())
                return

            if path == "/api/tunnel/stop":
                self._send_json(self.ctx.playit.stop())
                return

            if path == "/api/danger/reset-world":
                if self.ctx.mc.get_state()["state"] not in ("offline", "crashed"):
                    raise RuntimeError("Stop the server before resetting the world")
                if not hmac.compare_digest(str(body.get("confirm", "")), "RESET"):
                    raise ValueError("Type RESET to confirm")
                removed = reset_world_dirs(SERVER_DIR)
                self.ctx.mc.log(f"[MCHOST] Reset world directories: {', '.join(removed) or 'none'}", source="panel")
                self._send_json({"removed": removed})
                return

            if path == "/api/danger/wipe":
                if self.ctx.mc.get_state()["state"] not in ("offline", "crashed"):
                    raise RuntimeError("Stop the server before wiping server files")
                if not hmac.compare_digest(str(body.get("confirm", "")), "WIPE"):
                    raise ValueError("Type WIPE to confirm")
                wipe_server_dir(SERVER_DIR)
                self.ctx.mc.log("[MCHOST] Wiped all server files.", source="panel")
                self._send_json({"ok": True})
                return

            self._send_error_json("API endpoint not found", 404)
        except FileError as exc:
            self._send_error_json(str(exc), exc.status)
        except (ValueError, RuntimeError) as exc:
            self._send_error_json(str(exc), 400)
        except Exception as exc:
            self._send_error_json(f"Internal error: {exc}", 500)

    def do_PUT(self) -> None:
        self._body_consumed = False
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path not in ("/api/files/upload", "/api/modpacks/upload", "/api/content/upload"):
            self._send_error_json("Not found", 404)
            return
        if not self._origin_ok():
            self._send_error_json("Cross-origin request blocked", 403)
            return
        if not self._require_auth():
            return
        qs = urllib.parse.parse_qs(parsed.query)
        try:
            length = int(self.headers.get("Content-Length") or "0")
            if parsed.path == "/api/files/upload":
                rel = (qs.get("path") or [""])[0]
                res = save_uploaded_stream(SERVER_DIR, rel, self.rfile, length)
                self._body_consumed = True
                self._send_json(res)
                return

            if parsed.path == "/api/content/upload":
                kind = (qs.get("kind") or ["mod"])[0].lower().strip()
                raw_name = Path((qs.get("filename") or ["upload.jar"])[0]).name
                backup_first = (qs.get("backupFirst") or ["true"])[0].lower() == "true"
                if kind == "world":
                    if self.ctx.mc.get_state()["state"] not in ("offline", "crashed"):
                        raise RuntimeError("Stop the server before uploading a custom world")
                    low = raw_name.lower()
                    if not (low.endswith(".zip") or low.endswith(".tar.gz") or low.endswith(".tgz")):
                        raise FileError("World file must be .zip, .tar.gz, or .tgz", 400)
                    TMP_DIR.mkdir(parents=True, exist_ok=True)
                    safe_name = f"world-{secrets.token_hex(5)}-{raw_name}"
                    up = save_uploaded_stream(TMP_DIR, safe_name, self.rfile, length)
                    self._body_consumed = True
                    archive_path = TMP_DIR / Path(up["path"]).name
                    result = install_world_archive(archive_path, SERVER_DIR, backup_first=backup_first)
                    self.ctx.mc.log(
                        f"[WORLD] Installed custom world into {result['levelName']}/ ({result['filesExtracted']} files)",
                        source="panel",
                    )
                    self._send_json({"world": result, "content": list_installed_content(SERVER_DIR)})
                    return

                if kind in ("mod", "plugin"):
                    if not raw_name.lower().endswith(".jar"):
                        raise FileError("Mod or plugin file must be a .jar file", 400)
                elif kind == "datapack":
                    if not raw_name.lower().endswith(".zip"):
                        raise FileError("Datapack file must be a .zip file", 400)
                else:
                    raise FileError("kind must be mod, plugin, datapack, or world", 400)

                folder = target_subdir(SERVER_DIR, kind)
                folder.mkdir(parents=True, exist_ok=True)
                up = save_uploaded_stream(folder, raw_name, self.rfile, length)
                self._body_consumed = True
                self.ctx.mc.log(f"[CONTENT] Uploaded {kind}: {raw_name} ({up['size'] / 1024:.1f} KiB)", source="panel")
                self._send_json({"uploaded": up, "content": list_installed_content(SERVER_DIR)})
                return

            # /api/modpacks/upload
            raw_name = Path((qs.get("filename") or ["modpack.zip"])[0]).name
            if not (raw_name.lower().endswith(".mrpack") or raw_name.lower().endswith(".zip")):
                raise FileError("Modpack file must be .mrpack or .zip", 400)
            mem_s = (qs.get("memoryMb") or [""])[0]
            eula = (qs.get("eulaAccepted") or ["false"])[0].lower() == "true"
            TMP_DIR.mkdir(parents=True, exist_ok=True)
            safe_name = f"upload-{secrets.token_hex(6)}-{raw_name}"
            res = save_uploaded_stream(TMP_DIR, safe_name, self.rfile, length)
            self._body_consumed = True
            archive_path = TMP_DIR / Path(res["path"]).name
            state = self.ctx.mc.install_modpack_archive_async(
                archive_path=archive_path,
                memory_mb=int(mem_s) if mem_s else None,
                eula_accepted=eula,
            )
            self._send_json({"server": state}, status=202)
        except FileError as exc:
            self._send_error_json(str(exc), exc.status)
        except (ValueError, RuntimeError) as exc:
            self._send_error_json(str(exc), 400)
        except Exception as exc:
            self._send_error_json(f"Upload failed: {exc}", 500)


class ReusableThreadingHTTPServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def main() -> None:
    host = os.environ.get("MCHOST_HOST", "0.0.0.0")
    port = int(os.environ.get("MCHOST_PORT", os.environ.get("PORT", "8080")))

    ctx = PanelContext()
    ctx.start_background()

    class BoundHandler(PanelHandler):
        pass

    BoundHandler.ctx = ctx

    httpd = ReusableThreadingHTTPServer((host, port), BoundHandler)

    def _handle_exit(signum: int, frame: Any) -> None:
        print("\n[MCHOST] Shutting down panel cleanly...", flush=True)
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _handle_exit)
    signal.signal(signal.SIGTERM, _handle_exit)

    cs_name = os.environ.get("CODESPACE_NAME", "")
    cs_domain = os.environ.get("GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN", "")
    print("============================================================", flush=True)
    print("  MCHOST — Pterodactyl-style Minecraft Panel for Codespaces", flush=True)
    print(f"  Local URL : http://127.0.0.1:{port}", flush=True)
    if cs_name and cs_domain:
        print(f"  Codespace : https://{cs_name}-{port}.{cs_domain}", flush=True)
    print(f"  Auth      : {'Password enabled' if ctx.config.auth_enabled() else 'Disabled (local mode)'}", flush=True)
    if cs_name and ADMIN_PASSWORD_FILE.is_file() and not os.environ.get("MCHOST_PASSWORD"):
        print(f"  Password  : Generated on first boot — see {ADMIN_PASSWORD_FILE}", flush=True)
    print("============================================================", flush=True)

    try:
        httpd.serve_forever()
    finally:
        ctx.shutdown()
        httpd.server_close()


if __name__ == "__main__":
    main()
