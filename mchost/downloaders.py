"""Official Minecraft server JAR version lookup and downloader."""

from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

USER_AGENT = "MCHOST/1.0 (+https://github.com/IMpasta218/MCHOST)"

ALLOWED_HOSTS = {
    "fill.papermc.io",
    "fill-data.papermc.io",
    "api.purpurmc.org",
    "piston-meta.mojang.com",
    "piston-data.mojang.com",
    "launcher.mojang.com",
    "meta.fabricmc.net",
    "maven.fabricmc.net",
}

FALLBACK_VERSIONS = [
    "1.21.4",
    "1.21.3",
    "1.21.1",
    "1.20.6",
    "1.20.4",
    "1.20.1",
    "1.19.4",
    "1.18.2",
]

VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+(?:\.[0-9]+)?$")
SUPPORTED_SOFTWARE = ("paper", "purpur", "vanilla", "fabric")


def _check_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_HOSTS:
        raise ValueError(f"Blocked download URL host: {parsed.hostname}")


def _fetch_json(url: str, timeout: int = 15) -> Any:
    _check_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _download_file(
    url: str,
    dest: Path,
    progress_cb: Callable[[int, int, str], None] | None = None,
    expected_sha256: str = "",
) -> int:
    _check_url(url)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".jar.tmp")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    hasher = hashlib.sha256()
    downloaded = 0
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            # Verify final host after any redirect
            _check_url(resp.geturl())
            total = int(resp.headers.get("Content-Length") or 0)
            with open(tmp, "wb") as out:
                last_pct = -1
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    out.write(chunk)
                    hasher.update(chunk)
                    downloaded += len(chunk)
                    if progress_cb and total > 0:
                        pct = int((downloaded * 100) / total)
                        if pct != last_pct and (pct % 5 == 0 or pct == 100):
                            last_pct = pct
                            progress_cb(downloaded, total, f"Downloading... {pct}%")
        if downloaded < 100_000:
            raise ValueError("Downloaded file looks too small to be a valid server JAR")
        if expected_sha256:
            actual = hasher.hexdigest()
            if actual.lower() != expected_sha256.lower():
                raise ValueError(f"SHA-256 verification failed (expected {expected_sha256[:12]}..., got {actual[:12]}...)")
        os.replace(tmp, dest)
        return downloaded
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _sort_versions_desc(versions: list[str]) -> list[str]:
    def key(v: str) -> tuple[int, ...]:
        parts = []
        for p in v.split("."):
            try:
                parts.append(int(p))
            except ValueError:
                parts.append(0)
        return tuple(parts)

    filtered = [v for v in set(versions) if VERSION_RE.match(v)]
    return sorted(filtered, key=key, reverse=True)


def list_versions(software: str) -> dict[str, Any]:
    sw = software.lower().strip()
    if sw not in SUPPORTED_SOFTWARE:
        raise ValueError(f"Unsupported server software: {software}")
    try:
        if sw == "paper":
            data = _fetch_json("https://fill.papermc.io/v3/projects/paper")
            raw_versions: list[str] = []
            versions_obj = data.get("versions", {})
            if isinstance(versions_obj, dict):
                for group in versions_obj.values():
                    if isinstance(group, list):
                        raw_versions.extend(str(v) for v in group)
            elif isinstance(versions_obj, list):
                raw_versions = [str(v) for v in versions_obj]
            versions = _sort_versions_desc(raw_versions)[:40]
            return {"software": sw, "versions": versions or FALLBACK_VERSIONS, "live": True}

        if sw == "purpur":
            data = _fetch_json("https://api.purpurmc.org/v2/purpur")
            versions = _sort_versions_desc([str(v) for v in data.get("versions", [])])[:40]
            return {"software": sw, "versions": versions or FALLBACK_VERSIONS, "live": True}

        if sw == "vanilla":
            data = _fetch_json("https://piston-meta.mojang.com/mc/game/version_manifest_v2.json")
            releases = [
                str(entry["id"])
                for entry in data.get("versions", [])
                if entry.get("type") == "release" and "id" in entry
            ]
            versions = _sort_versions_desc(releases)[:40]
            return {"software": sw, "versions": versions or FALLBACK_VERSIONS, "live": True}

        if sw == "fabric":
            data = _fetch_json("https://meta.fabricmc.net/v2/versions/game")
            releases = [str(entry["version"]) for entry in data if entry.get("stable") and "version" in entry]
            versions = _sort_versions_desc(releases)[:40]
            return {"software": sw, "versions": versions or FALLBACK_VERSIONS, "live": True}
    except (urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
        return {"software": sw, "versions": FALLBACK_VERSIONS, "live": False, "warning": str(exc)}

    return {"software": sw, "versions": FALLBACK_VERSIONS, "live": False}


def resolve_download(software: str, version: str) -> dict[str, str]:
    sw = software.lower().strip()
    ver = version.strip()
    if sw not in SUPPORTED_SOFTWARE:
        raise ValueError(f"Unsupported server software: {software}")
    if not VERSION_RE.match(ver):
        raise ValueError(f"Invalid Minecraft version: {version}")

    if sw == "paper":
        builds_url = f"https://fill.papermc.io/v3/projects/paper/versions/{ver}/builds"
        builds = _fetch_json(builds_url)
        if not isinstance(builds, list) or not builds:
            raise ValueError(f"No Paper builds found for {ver}")
        stable = [b for b in builds if b.get("channel") == "STABLE"]
        chosen = (stable or builds)[0]
        # Paper Fill v3 orders newest first; guard if ascending
        if len(stable or builds) > 1 and (stable or builds)[-1].get("id", 0) > chosen.get("id", 0):
            chosen = (stable or builds)[-1]
        downloads = chosen.get("downloads", {})
        artifact = downloads.get("server:default") or downloads.get("application")
        if not isinstance(artifact, dict):
            raise ValueError("Could not locate Paper server download metadata")
        url = artifact.get("url", "")
        if not url and artifact.get("name"):
            url = f"{builds_url}/{chosen['id']}/downloads/{artifact['name']}"
        sha256 = (
            artifact.get("checksums", {}).get("sha256", "")
            if isinstance(artifact.get("checksums"), dict)
            else artifact.get("sha256", "")
        )
        return {
            "url": url,
            "sha256": sha256,
            "label": f"Paper {ver} (build #{chosen.get('id', '?')})",
        }

    if sw == "purpur":
        url = f"https://api.purpurmc.org/v2/purpur/{ver}/latest/download"
        return {"url": url, "sha256": "", "label": f"Purpur {ver} (latest)"}

    if sw == "vanilla":
        manifest = _fetch_json("https://piston-meta.mojang.com/mc/game/version_manifest_v2.json")
        entry = next((v for v in manifest.get("versions", []) if v.get("id") == ver), None)
        if not entry:
            raise ValueError(f"Vanilla version {ver} not found in Mojang manifest")
        meta = _fetch_json(entry["url"])
        server_dl = meta.get("downloads", {}).get("server", {})
        if not server_dl.get("url"):
            raise ValueError(f"No server JAR available for Vanilla {ver}")
        return {"url": server_dl["url"], "sha256": "", "label": f"Vanilla {ver}"}

    if sw == "fabric":
        loaders = _fetch_json("https://meta.fabricmc.net/v2/versions/loader")
        installers = _fetch_json("https://meta.fabricmc.net/v2/versions/installer")
        loader_ver = next((x["version"] for x in loaders if x.get("stable")), loaders[0]["version"])
        installer_ver = next((x["version"] for x in installers if x.get("stable")), installers[0]["version"])
        url = f"https://meta.fabricmc.net/v2/versions/loader/{ver}/{loader_ver}/{installer_ver}/server/jar"
        return {
            "url": url,
            "sha256": "",
            "label": f"Fabric {ver} (loader {loader_ver}, installer {installer_ver})",
        }

    raise ValueError(f"Unsupported software: {software}")


def install_server_jar(
    software: str,
    version: str,
    dest_path: Path,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    if progress_cb:
        progress_cb(0, 0, f"Resolving {software} {version} download...")
    info = resolve_download(software, version)
    if progress_cb:
        progress_cb(0, 0, f"Found {info['label']}. Starting download...")
    size = _download_file(info["url"], dest_path, progress_cb=progress_cb, expected_sha256=info["sha256"])
    return {
        "software": software.lower().strip(),
        "version": version.strip(),
        "label": info["label"],
        "size": size,
        "jarFile": dest_path.name,
    }
