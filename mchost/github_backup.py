"""GitHub Releases backup integration (supports up to 2 GB per .tar.gz asset)."""

from __future__ import annotations

import json
import os
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .files import FileError, resolve_backup_file

USER_AGENT = "MCHOST/1.2 (+https://github.com/IMpasta218/MCHOST)"
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
TAG_PREFIX = "mchost-backup-"
ALLOWED_DL_HOSTS = {
    "api.github.com",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
}


def _validate_repo(repo: str) -> str:
    cleaned = repo.strip().strip("/")
    if not REPO_RE.match(cleaned):
        raise ValueError("Repository must be in 'owner/repo' format")
    return cleaned


def _gh_request(
    url: str,
    token: str,
    method: str = "GET",
    payload: Any = None,
    raw_bytes: bytes | None = None,
    content_type: str = "application/json",
    accept: str = "application/vnd.github+json",
    timeout: int = 30,
) -> tuple[int, Any]:
    hdrs = {
        "User-Agent": USER_AGENT,
        "Accept": accept,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        hdrs["Content-Type"] = content_type
    elif raw_bytes is not None:
        data = raw_bytes
        hdrs["Content-Type"] = content_type
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            if not raw:
                return resp.status, {}
            try:
                return resp.status, json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return resp.status, {"raw": raw.decode("utf-8", errors="replace")}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            err_msg = json.loads(body).get("message", body)
        except json.JSONDecodeError:
            err_msg = body or exc.reason
        raise RuntimeError(f"GitHub API HTTP {exc.code}: {err_msg}") from exc


def get_repo_info(repo: str, token: str) -> dict[str, Any]:
    valid = _validate_repo(repo)
    _, data = _gh_request(f"https://api.github.com/repos/{valid}", token)
    return {
        "repo": valid,
        "private": bool(data.get("private", False)),
        "url": data.get("html_url", f"https://github.com/{valid}"),
        "defaultBranch": data.get("default_branch", "main"),
        "canPush": bool((data.get("permissions") or {}).get("push", False)),
    }


def list_github_backups(repo: str, token: str) -> dict[str, Any]:
    valid = _validate_repo(repo)
    info = get_repo_info(valid, token)
    _, releases = _gh_request(f"https://api.github.com/repos/{valid}/releases?per_page=30", token)
    items: list[dict[str, Any]] = []
    if isinstance(releases, list):
        for rel in releases:
            tag = str(rel.get("tag_name", ""))
            if not tag.startswith(TAG_PREFIX):
                continue
            assets = [a for a in (rel.get("assets") or []) if str(a.get("name", "")).endswith(".tar.gz")]
            asset = assets[0] if assets else None
            items.append(
                {
                    "releaseId": int(rel.get("id", 0)),
                    "tag": tag,
                    "name": rel.get("name") or tag,
                    "createdAt": rel.get("created_at", ""),
                    "url": rel.get("html_url", ""),
                    "assetId": int(asset["id"]) if asset else 0,
                    "filename": asset.get("name", "") if asset else "",
                    "size": int(asset.get("size", 0)) if asset else 0,
                }
            )
    return {"repo": valid, "repoInfo": info, "backups": items}


def upload_backup_to_github(
    repo: str,
    token: str,
    archive_path: Path,
    label: str = "",
) -> dict[str, Any]:
    if not token:
        raise ValueError("A GitHub token with 'repo' / 'contents:write' access is required to upload backups.")
    valid = _validate_repo(repo)
    if not archive_path.is_file():
        raise FileError("Local backup file not found", 404)
    size = archive_path.stat().st_size
    if size > 1950 * 1024 * 1024:
        raise ValueError("Backup exceeds GitHub Release asset limit (~2 GB). Trim worlds/logs before uploading.")

    info = get_repo_info(valid, token)
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", (label or archive_path.stem)).strip("-")[:40] or "world"
    tag = f"{TAG_PREFIX}{slug}-{secrets.token_hex(3)}"
    rel_name = f"Backup: {label or archive_path.stem}"
    body_text = (
        f"Automated MCHOST Minecraft server backup (`{archive_path.name}`, {size / 1048576:.1f} MiB).\n"
        f"Restore directly from the MCHOST **Backups** tab."
    )

    _, rel = _gh_request(
        f"https://api.github.com/repos/{valid}/releases",
        token,
        method="POST",
        payload={
            "tag_name": tag,
            "name": rel_name,
            "body": body_text,
            "draft": False,
            "prerelease": True,
            "target_commitish": info.get("defaultBranch", "main"),
        },
    )

    release_id = int(rel["id"])
    upload_url_tpl = str(rel.get("upload_url", "")).split("{", 1)[0]
    if not upload_url_tpl:
        raise RuntimeError("GitHub did not return a release upload URL")

    encoded_name = urllib.parse.quote(archive_path.name, safe="")
    upload_url = f"{upload_url_tpl}?name={encoded_name}"
    parsed = urllib.parse.urlparse(upload_url)
    if parsed.scheme != "https" or parsed.hostname != "uploads.github.com":
        raise ValueError(f"Unexpected upload host: {parsed.hostname}")

    raw_bytes = archive_path.read_bytes()
    try:
        _, asset = _gh_request(
            upload_url,
            token,
            method="POST",
            raw_bytes=raw_bytes,
            content_type="application/gzip",
            timeout=300,
        )
    except Exception:
        # Clean up empty release on upload failure
        try:
            _gh_request(f"https://api.github.com/repos/{valid}/releases/{release_id}", token, method="DELETE")
        except Exception:
            pass
        raise

    return {
        "releaseId": release_id,
        "tag": tag,
        "name": rel_name,
        "url": rel.get("html_url", ""),
        "assetId": int(asset.get("id", 0)),
        "filename": asset.get("name", archive_path.name),
        "size": int(asset.get("size", size)),
        "private": info["private"],
    }


def download_github_backup(
    repo: str,
    token: str,
    asset_id: int,
    filename: str,
    backups_dir: Path,
) -> dict[str, Any]:
    valid = _validate_repo(repo)
    safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "-", Path(filename).name)
    if not safe_name.endswith(".tar.gz"):
        safe_name = f"gh-{asset_id}.tar.gz"
    backups_dir.mkdir(parents=True, exist_ok=True)
    dest = backups_dir / safe_name
    tmp = backups_dir / f".{safe_name}.tmp"

    url = f"https://api.github.com/repos/{valid}/releases/assets/{int(asset_id)}"
    hdrs = {
        "User-Agent": USER_AGENT,
        "Accept": "application/octet-stream",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=hdrs, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            final_host = urllib.parse.urlparse(resp.geturl()).hostname or ""
            if final_host not in ALLOWED_DL_HOSTS:
                raise ValueError(f"Blocked redirect host: {final_host}")
            with open(tmp, "wb") as out:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    out.write(chunk)
        os.replace(tmp, dest)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise

    st = dest.stat()
    return {
        "id": dest.name,
        "name": dest.name.removesuffix(".tar.gz"),
        "filename": dest.name,
        "size": st.st_size,
        "createdAt": int(st.st_mtime * 1000),
    }


def delete_github_backup(repo: str, token: str, release_id: int) -> None:
    if not token:
        raise ValueError("GitHub token is required to delete remote backups.")
    valid = _validate_repo(repo)
    _gh_request(f"https://api.github.com/repos/{valid}/releases/{int(release_id)}", token, method="DELETE")
