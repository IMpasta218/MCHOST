"""Official Minecraft server software, proxy, and modloader downloaders & installers."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable

from .config import BUILDTOOLS_DIR, TMP_DIR

USER_AGENT = "MCHOST/1.1 (+https://github.com/IMpasta218/MCHOST)"

ALLOWED_HOSTS = {
    "fill.papermc.io",
    "fill-data.papermc.io",
    "api.purpurmc.org",
    "ci.pufferfish.host",
    "hub.spigotmc.org",
    "ci.md-5.net",
    "piston-meta.mojang.com",
    "piston-data.mojang.com",
    "launcher.mojang.com",
    "meta.fabricmc.net",
    "maven.fabricmc.net",
    "meta.quiltmc.org",
    "maven.quiltmc.org",
    "maven.neoforged.net",
    "files.minecraftforge.net",
    "maven.minecraftforge.net",
    "api.modrinth.com",
    "cdn.modrinth.com",
    "api.curseforge.com",
    "edge.forgecdn.net",
    "mediafilez.forgecdn.net",
    "download.geysermc.org",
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
    "1.16.5",
    "1.12.2",
]

VERSION_RE = re.compile(r"^[0-9]+(?:\.[0-9]+){1,3}$")
SAFE_VER_RE = re.compile(r"^[A-Za-z0-9._+-]{1,64}$")

SOFTWARE_CATALOG: list[dict[str, Any]] = [
    {
        "id": "paper",
        "name": "Paper",
        "category": "plugins",
        "badge": "Recommended",
        "description": "High-performance Spigot/Bukkit fork supporting plugins.",
        "hasLoaderVersions": False,
        "usesBuildTools": False,
    },
    {
        "id": "purpur",
        "name": "Purpur",
        "category": "plugins",
        "badge": "Plugins",
        "description": "Paper fork with extra gameplay customization options.",
        "hasLoaderVersions": False,
        "usesBuildTools": False,
    },
    {
        "id": "pufferfish",
        "name": "Pufferfish",
        "category": "plugins",
        "badge": "Performance",
        "description": "Highly optimized Paper fork for larger player counts.",
        "hasLoaderVersions": False,
        "usesBuildTools": False,
    },
    {
        "id": "folia",
        "name": "Folia",
        "category": "plugins",
        "badge": "Multithreaded",
        "description": "PaperMC's regionized multithreaded server software.",
        "hasLoaderVersions": False,
        "usesBuildTools": False,
    },
    {
        "id": "spigot",
        "name": "Spigot",
        "category": "plugins",
        "badge": "BuildTools",
        "description": "Classic Bukkit-based plugin server compiled via official BuildTools (~2–4 min).",
        "hasLoaderVersions": False,
        "usesBuildTools": True,
    },
    {
        "id": "craftbukkit",
        "name": "CraftBukkit",
        "category": "plugins",
        "badge": "BuildTools",
        "description": "Original Bukkit server compiled via official SpigotMC BuildTools (~2–4 min).",
        "hasLoaderVersions": False,
        "usesBuildTools": True,
    },
    {
        "id": "fabric",
        "name": "Fabric",
        "category": "modloaders",
        "badge": "Mods",
        "description": "Lightweight, fast-updating modern modloader.",
        "hasLoaderVersions": True,
        "usesBuildTools": False,
    },
    {
        "id": "quilt",
        "name": "Quilt",
        "category": "modloaders",
        "badge": "Mods",
        "description": "Modern modloader compatible with most Fabric mods.",
        "hasLoaderVersions": True,
        "usesBuildTools": False,
    },
    {
        "id": "neoforge",
        "name": "NeoForge",
        "category": "modloaders",
        "badge": "Mods",
        "description": "Next-generation Forge successor for Minecraft 1.20.2+.",
        "hasLoaderVersions": True,
        "usesBuildTools": False,
    },
    {
        "id": "forge",
        "name": "Forge",
        "category": "modloaders",
        "badge": "Mods",
        "description": "Classic modloader supporting the widest legacy & modern mod library.",
        "hasLoaderVersions": True,
        "usesBuildTools": False,
    },
    {
        "id": "velocity",
        "name": "Velocity",
        "category": "proxies",
        "badge": "Proxy",
        "description": "Modern, fast, secure proxy by PaperMC to link multiple servers.",
        "hasLoaderVersions": False,
        "usesBuildTools": False,
    },
    {
        "id": "bungeecord",
        "name": "BungeeCord",
        "category": "proxies",
        "badge": "Proxy",
        "description": "Classic SpigotMC proxy for multi-server Minecraft networks.",
        "hasLoaderVersions": False,
        "usesBuildTools": False,
    },
    {
        "id": "waterfall",
        "name": "Waterfall",
        "category": "proxies",
        "badge": "Legacy Proxy",
        "description": "PaperMC's legacy BungeeCord fork (archived in favor of Velocity).",
        "hasLoaderVersions": False,
        "usesBuildTools": False,
    },
    {
        "id": "vanilla",
        "name": "Vanilla",
        "category": "vanilla",
        "badge": "Official",
        "description": "Unmodified official Minecraft Java Edition server from Mojang.",
        "hasLoaderVersions": False,
        "usesBuildTools": False,
    },
]

SUPPORTED_SOFTWARE = {item["id"] for item in SOFTWARE_CATALOG}


def check_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_HOSTS:
        raise ValueError(f"Blocked download URL host: {parsed.hostname}")


def fetch_json(url: str, headers: dict[str, str] | None = None, timeout: int = 20) -> Any:
    check_url(url)
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_text(url: str, timeout: int = 20) -> str:
    check_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def download_file(
    url: str,
    dest: Path,
    progress_cb: Callable[[int, int, str], None] | None = None,
    expected_sha256: str = "",
    expected_sha512: str = "",
    expected_sha1: str = "",
    min_bytes: int = 50_000,
    headers: dict[str, str] | None = None,
    label: str = "file",
) -> int:
    check_url(url)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.part")
    hdrs = {"User-Agent": USER_AGENT}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    h256 = hashlib.sha256() if expected_sha256 else None
    h512 = hashlib.sha512() if expected_sha512 else None
    h1 = hashlib.sha1() if expected_sha1 else None
    downloaded = 0
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            check_url(resp.geturl())
            total = int(resp.headers.get("Content-Length") or 0)
            with open(tmp, "wb") as out:
                last_pct = -1
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    out.write(chunk)
                    if h256:
                        h256.update(chunk)
                    if h512:
                        h512.update(chunk)
                    if h1:
                        h1.update(chunk)
                    downloaded += len(chunk)
                    if progress_cb and total > 0:
                        pct = int((downloaded * 100) / total)
                        if pct != last_pct and (pct % 10 == 0 or pct == 100):
                            last_pct = pct
                            progress_cb(downloaded, total, f"Downloading {label}... {pct}%")
        if downloaded < min_bytes:
            raise ValueError(f"Downloaded {label} is unexpectedly small ({downloaded} bytes)")
        if h256 and h256.hexdigest().lower() != expected_sha256.lower():
            raise ValueError(f"SHA-256 checksum mismatch for {label}")
        if h512 and h512.hexdigest().lower() != expected_sha512.lower():
            raise ValueError(f"SHA-512 checksum mismatch for {label}")
        if h1 and h1.hexdigest().lower() != expected_sha1.lower():
            raise ValueError(f"SHA-1 checksum mismatch for {label}")
        os.replace(tmp, dest)
        return downloaded
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _sort_versions_desc(versions: list[str]) -> list[str]:
    def key(v: str) -> tuple[int, ...]:
        parts = []
        for p in re.split(r"[.-]", v):
            if p.isdigit():
                parts.append(int(p))
            else:
                parts.append(-1)
        return tuple(parts)

    return sorted(set(versions), key=key, reverse=True)


def _fill_v3_versions(project: str) -> list[str]:
    data = fetch_json(f"https://fill.papermc.io/v3/projects/{project}")
    raw: list[str] = []
    versions_obj = data.get("versions", {})
    if isinstance(versions_obj, dict):
        for group in versions_obj.values():
            if isinstance(group, list):
                raw.extend(str(v) for v in group)
    elif isinstance(versions_obj, list):
        raw = [str(v) for v in versions_obj]
    return _sort_versions_desc([v for v in raw if SAFE_VER_RE.match(v)])[:45]


def _fill_v3_download(project: str, version: str) -> dict[str, str]:
    builds_url = f"https://fill.papermc.io/v3/projects/{project}/versions/{version}/builds"
    builds = fetch_json(builds_url)
    if not isinstance(builds, list) or not builds:
        raise ValueError(f"No {project.capitalize()} builds found for {version}")
    stable = [b for b in builds if b.get("channel") == "STABLE"]
    pool = stable or builds
    chosen = max(pool, key=lambda b: int(b.get("id", 0)))
    downloads = chosen.get("downloads", {})
    artifact = downloads.get("server:default") or downloads.get("application")
    if not isinstance(artifact, dict):
        raise ValueError(f"Could not locate {project} download artifact")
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
        "label": f"{project.capitalize()} {version} (build #{chosen.get('id', '?')})",
    }


def _neoforge_mc_from_version(nf_ver: str) -> str:
    """Convert NeoForge version (e.g. 21.1.77) to Minecraft version (e.g. 1.21.1)."""
    parts = nf_ver.split(".")
    if len(parts) < 3:
        return ""
    if parts[0].isdigit() and parts[1].isdigit():
        major = int(parts[0])
        minor = int(parts[1])
        if major >= 20:
            return f"1.{major}" if minor == 0 else f"1.{major}.{minor}"
    return ""


def _parse_neoforge_metadata() -> dict[str, list[str]]:
    xml_text = fetch_text("https://maven.neoforged.net/releases/net/neoforged/neoforge/maven-metadata.xml")
    root = ET.fromstring(xml_text)
    grouped: dict[str, list[str]] = {}
    for el in root.findall("./versioning/versions/version"):
        ver = (el.text or "").strip()
        if not ver or "alpha" in ver.lower():
            continue
        mc = _neoforge_mc_from_version(ver)
        if not mc:
            continue
        grouped.setdefault(mc, []).append(ver)
    for mc in grouped:
        grouped[mc] = _sort_versions_desc(grouped[mc])
    return grouped


def _pufferfish_jobs() -> list[dict[str, str]]:
    data = fetch_json("https://ci.pufferfish.host/api/json?tree=jobs[name,url]")
    jobs = []
    for job in data.get("jobs", []):
        name = str(job.get("name", ""))
        url = str(job.get("url", ""))
        m = re.search(r"(\d+\.\d+(?:\.\d+)?)", name)
        if m and "purpur" not in name.lower():
            jobs.append({"version": m.group(1), "name": name, "url": url.rstrip("/")})
    return sorted(jobs, key=lambda j: tuple(int(p) for p in j["version"].split(".")), reverse=True)


def list_versions(software: str) -> dict[str, Any]:
    sw = software.lower().strip()
    if sw not in SUPPORTED_SOFTWARE:
        raise ValueError(f"Unsupported server software: {software}")
    try:
        if sw in ("paper", "folia", "velocity", "waterfall"):
            versions = _fill_v3_versions(sw)
            return {"software": sw, "versions": versions or FALLBACK_VERSIONS, "live": True}

        if sw == "purpur":
            data = fetch_json("https://api.purpurmc.org/v2/purpur")
            versions = _sort_versions_desc([str(v) for v in data.get("versions", [])])[:45]
            return {"software": sw, "versions": versions or FALLBACK_VERSIONS, "live": True}

        if sw == "pufferfish":
            jobs = _pufferfish_jobs()
            versions = []
            seen = set()
            for j in jobs:
                if j["version"] not in seen:
                    seen.add(j["version"])
                    versions.append(j["version"])
            return {"software": sw, "versions": versions or ["1.21.1", "1.20.4", "1.19.4"], "live": bool(versions)}

        if sw == "bungeecord":
            return {"software": sw, "versions": ["latest"], "live": True}

        if sw in ("vanilla", "spigot", "craftbukkit"):
            data = fetch_json("https://piston-meta.mojang.com/mc/game/version_manifest_v2.json")
            releases = [
                str(entry["id"])
                for entry in data.get("versions", [])
                if entry.get("type") == "release" and VERSION_RE.match(str(entry.get("id", "")))
            ]
            versions = _sort_versions_desc(releases)[:45]
            return {"software": sw, "versions": versions or FALLBACK_VERSIONS, "live": True}

        if sw == "fabric":
            data = fetch_json("https://meta.fabricmc.net/v2/versions/game")
            releases = [str(entry["version"]) for entry in data if entry.get("stable") and "version" in entry]
            versions = _sort_versions_desc(releases)[:45]
            return {"software": sw, "versions": versions or FALLBACK_VERSIONS, "live": True}

        if sw == "quilt":
            data = fetch_json("https://meta.quiltmc.org/v3/versions/game")
            releases = [str(entry["version"]) for entry in data if entry.get("stable") and "version" in entry]
            versions = _sort_versions_desc(releases)[:45]
            return {"software": sw, "versions": versions or FALLBACK_VERSIONS, "live": True}

        if sw == "neoforge":
            grouped = _parse_neoforge_metadata()
            versions = _sort_versions_desc(list(grouped.keys()))[:30]
            return {"software": sw, "versions": versions or ["1.21.4", "1.21.1", "1.20.4"], "live": bool(versions)}

        if sw == "forge":
            data = fetch_json("https://files.minecraftforge.net/net/minecraftforge/forge/promotions_slim.json")
            promos = data.get("promos", {})
            mc_vers = []
            for key in promos.keys():
                if key.endswith("-recommended") or key.endswith("-latest"):
                    mc = key.rsplit("-", 1)[0]
                    if VERSION_RE.match(mc):
                        mc_vers.append(mc)
            versions = _sort_versions_desc(mc_vers)[:40]
            return {"software": sw, "versions": versions or FALLBACK_VERSIONS, "live": bool(versions)}
    except Exception as exc:
        fallback = ["latest"] if sw == "bungeecord" else FALLBACK_VERSIONS
        return {"software": sw, "versions": fallback, "live": False, "warning": str(exc)}

    return {"software": sw, "versions": FALLBACK_VERSIONS, "live": False}


def list_loader_versions(software: str, mc_version: str) -> dict[str, Any]:
    sw = software.lower().strip()
    mc = mc_version.strip()
    try:
        if sw == "fabric":
            data = fetch_json("https://meta.fabricmc.net/v2/versions/loader")
            vers = [str(x["version"]) for x in data if x.get("stable")] or [str(x["version"]) for x in data]
            return {"software": sw, "mcVersion": mc, "loaders": vers[:25]}

        if sw == "quilt":
            data = fetch_json("https://meta.quiltmc.org/v3/versions/loader")
            vers = [str(x["version"]) for x in data if "beta" not in str(x.get("version", "")).lower()]
            if not vers:
                vers = [str(x["version"]) for x in data]
            return {"software": sw, "mcVersion": mc, "loaders": vers[:25]}

        if sw == "neoforge":
            grouped = _parse_neoforge_metadata()
            vers = grouped.get(mc, [])
            return {"software": sw, "mcVersion": mc, "loaders": vers[:30]}

        if sw == "forge":
            data = fetch_json("https://files.minecraftforge.net/net/minecraftforge/forge/promotions_slim.json")
            promos = data.get("promos", {})
            vers: list[str] = []
            for suffix in ("-recommended", "-latest"):
                v = promos.get(f"{mc}{suffix}")
                if v and str(v) not in vers:
                    vers.append(str(v))
            return {"software": sw, "mcVersion": mc, "loaders": vers}
    except Exception as exc:
        return {"software": sw, "mcVersion": mc, "loaders": [], "warning": str(exc)}
    return {"software": sw, "mcVersion": mc, "loaders": []}


def _run_java_installer(
    cmd: list[str],
    cwd: Path,
    progress_cb: Callable[[int, int, str], None] | None = None,
    timeout: int = 420,
) -> None:
    if progress_cb:
        progress_cb(0, 0, f"Running: {' '.join(cmd)}")
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        shell=False,
    )
    assert proc.stdout is not None
    lines_seen = 0
    for raw in proc.stdout:
        line = raw.strip()
        if not line:
            continue
        lines_seen += 1
        if progress_cb and (lines_seen <= 6 or lines_seen % 12 == 0 or "success" in line.lower() or "error" in line.lower() or "failed" in line.lower() or "done" in line.lower()):
            progress_cb(0, 0, line[:220])
    rc = proc.wait(timeout=timeout)
    if rc != 0:
        raise RuntimeError(f"Installer exited with code {rc}")


def _install_buildtools(
    software: str,
    version: str,
    dest_jar: Path,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    BUILDTOOLS_DIR.mkdir(parents=True, exist_ok=True)
    bt_jar = BUILDTOOLS_DIR / "BuildTools.jar"
    if progress_cb:
        progress_cb(0, 0, "Downloading official SpigotMC BuildTools.jar...")
    download_file(
        "https://hub.spigotmc.org/jenkins/job/BuildTools/lastSuccessfulBuild/artifact/target/BuildTools.jar",
        bt_jar,
        progress_cb=progress_cb,
        label="BuildTools.jar",
    )
    target = "craftbukkit" if software == "craftbukkit" else "spigot"
    if progress_cb:
        progress_cb(0, 0, f"Compiling {target.capitalize()} {version} with BuildTools (this takes 2–4 minutes)...")
    _run_java_installer(
        ["java", "-jar", "BuildTools.jar", "--rev", version, "--compile", target],
        cwd=BUILDTOOLS_DIR,
        progress_cb=progress_cb,
        timeout=900,
    )
    prefix = "craftbukkit-" if target == "craftbukkit" else "spigot-"
    candidates = sorted(BUILDTOOLS_DIR.glob(f"{prefix}{version}*.jar"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not candidates:
        candidates = sorted(BUILDTOOLS_DIR.glob(f"{prefix}*.jar"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not candidates:
        raise RuntimeError(f"BuildTools finished but no {prefix}*.jar was found")
    shutil.copy2(candidates[0], dest_jar)
    return {
        "software": software,
        "version": version,
        "loaderVersion": "",
        "label": f"{target.capitalize()} {version} (BuildTools)",
        "launchMode": "jar",
        "jarFile": dest_jar.name,
        "argsFile": "",
        "size": dest_jar.stat().st_size,
    }


def _find_unix_args(server_dir: Path, subdir_glob: str) -> str:
    matches = sorted(server_dir.glob(subdir_glob), key=lambda p: p.stat().st_mtime, reverse=True)
    if matches:
        return matches[0].relative_to(server_dir).as_posix()
    return ""


def install_server_software(
    software: str,
    version: str,
    server_dir: Path,
    jar_file: str = "server.jar",
    loader_version: str = "",
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    sw = software.lower().strip()
    ver = version.strip()
    if sw not in SUPPORTED_SOFTWARE:
        raise ValueError(f"Unsupported server software: {software}")
    if not SAFE_VER_RE.match(ver):
        raise ValueError(f"Invalid version: {version}")
    if loader_version and not SAFE_VER_RE.match(loader_version):
        raise ValueError(f"Invalid loader version: {loader_version}")

    server_dir.mkdir(parents=True, exist_ok=True)
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    dest_jar = server_dir / (jar_file or "server.jar")

    if progress_cb:
        progress_cb(0, 0, f"Preparing {sw} {ver}...")

    # ---- PaperMC Fill v3 projects (Paper, Folia, Velocity, Waterfall) ----
    if sw in ("paper", "folia", "velocity", "waterfall"):
        info = _fill_v3_download(sw, ver)
        size = download_file(info["url"], dest_jar, progress_cb=progress_cb, expected_sha256=info["sha256"], label=info["label"])
        return {
            "software": sw,
            "version": ver,
            "loaderVersion": "",
            "label": info["label"],
            "launchMode": "jar",
            "jarFile": dest_jar.name,
            "argsFile": "",
            "size": size,
        }

    # ---- Purpur ----
    if sw == "purpur":
        url = f"https://api.purpurmc.org/v2/purpur/{ver}/latest/download"
        size = download_file(url, dest_jar, progress_cb=progress_cb, label=f"Purpur {ver}")
        return {
            "software": sw,
            "version": ver,
            "loaderVersion": "",
            "label": f"Purpur {ver} (latest)",
            "launchMode": "jar",
            "jarFile": dest_jar.name,
            "argsFile": "",
            "size": size,
        }

    # ---- Pufferfish ----
    if sw == "pufferfish":
        jobs = _pufferfish_jobs()
        job = next((j for j in jobs if j["version"] == ver), jobs[0] if jobs else None)
        if not job:
            raise ValueError(f"No Pufferfish CI build found for {ver}")
        info = fetch_json(f"{job['url']}/lastSuccessfulBuild/api/json?tree=number,artifacts[relativePath,fileName]")
        jar_art = next((a for a in info.get("artifacts", []) if str(a.get("fileName", "")).endswith(".jar")), None)
        if not jar_art:
            raise ValueError(f"No JAR artifact found in Pufferfish build for {ver}")
        dl_url = f"{job['url']}/lastSuccessfulBuild/artifact/{jar_art['relativePath']}"
        label = f"Pufferfish {ver} (build #{info.get('number', '?')})"
        size = download_file(dl_url, dest_jar, progress_cb=progress_cb, label=label)
        return {
            "software": sw,
            "version": ver,
            "loaderVersion": "",
            "label": label,
            "launchMode": "jar",
            "jarFile": dest_jar.name,
            "argsFile": "",
            "size": size,
        }

    # ---- BungeeCord ----
    if sw == "bungeecord":
        dl_url = "https://ci.md-5.net/job/BungeeCord/lastSuccessfulBuild/artifact/bootstrap/target/BungeeCord.jar"
        size = download_file(dl_url, dest_jar, progress_cb=progress_cb, label="BungeeCord (latest)")
        return {
            "software": sw,
            "version": "latest",
            "loaderVersion": "",
            "label": "BungeeCord (latest build)",
            "launchMode": "jar",
            "jarFile": dest_jar.name,
            "argsFile": "",
            "size": size,
        }

    # ---- Spigot / CraftBukkit via BuildTools ----
    if sw in ("spigot", "craftbukkit"):
        return _install_buildtools(sw, ver, dest_jar, progress_cb=progress_cb)

    # ---- Vanilla ----
    if sw == "vanilla":
        manifest = fetch_json("https://piston-meta.mojang.com/mc/game/version_manifest_v2.json")
        entry = next((v for v in manifest.get("versions", []) if v.get("id") == ver), None)
        if not entry:
            raise ValueError(f"Vanilla version {ver} not found in Mojang manifest")
        meta = fetch_json(entry["url"])
        server_dl = meta.get("downloads", {}).get("server", {})
        if not server_dl.get("url"):
            raise ValueError(f"No server JAR available for Vanilla {ver}")
        size = download_file(
            server_dl["url"],
            dest_jar,
            progress_cb=progress_cb,
            expected_sha1=server_dl.get("sha1", ""),
            label=f"Vanilla {ver}",
        )
        return {
            "software": sw,
            "version": ver,
            "loaderVersion": "",
            "label": f"Vanilla {ver}",
            "launchMode": "jar",
            "jarFile": dest_jar.name,
            "argsFile": "",
            "size": size,
        }

    # ---- Fabric ----
    if sw == "fabric":
        loaders = fetch_json("https://meta.fabricmc.net/v2/versions/loader")
        installers = fetch_json("https://meta.fabricmc.net/v2/versions/installer")
        chosen_loader = loader_version or next((x["version"] for x in loaders if x.get("stable")), loaders[0]["version"])
        installer_ver = next((x["version"] for x in installers if x.get("stable")), installers[0]["version"])
        url = f"https://meta.fabricmc.net/v2/versions/loader/{ver}/{chosen_loader}/{installer_ver}/server/jar"
        label = f"Fabric {ver} (loader {chosen_loader})"
        size = download_file(url, dest_jar, progress_cb=progress_cb, label=label)
        return {
            "software": sw,
            "version": ver,
            "loaderVersion": chosen_loader,
            "label": label,
            "launchMode": "jar",
            "jarFile": dest_jar.name,
            "argsFile": "",
            "size": size,
        }

    # ---- Quilt ----
    if sw == "quilt":
        installers = fetch_json("https://meta.quiltmc.org/v3/versions/installer")
        installer_url = installers[0].get("url", "")
        if not installer_url:
            raise ValueError("Could not find Quilt installer URL")
        if not loader_version:
            l_data = list_loader_versions("quilt", ver)
            if not l_data["loaders"]:
                raise ValueError("Could not find any Quilt loader versions")
            loader_version = l_data["loaders"][0]
        inst_jar = TMP_DIR / "quilt-installer.jar"
        download_file(installer_url, inst_jar, progress_cb=progress_cb, label="quilt-installer.jar")
        _run_java_installer(
            [
                "java",
                "-jar",
                str(inst_jar),
                "install",
                "server",
                ver,
                loader_version,
                f"--install-dir={server_dir}",
                "--download-server",
            ],
            cwd=server_dir,
            progress_cb=progress_cb,
        )
        inst_jar.unlink(missing_ok=True)
        launch_jar = server_dir / "quilt-server-launch.jar"
        if not launch_jar.is_file():
            raise RuntimeError("Quilt installer completed but quilt-server-launch.jar was not created")
        return {
            "software": sw,
            "version": ver,
            "loaderVersion": loader_version,
            "label": f"Quilt {ver} (loader {loader_version})",
            "launchMode": "jar",
            "jarFile": "quilt-server-launch.jar",
            "argsFile": "",
            "size": launch_jar.stat().st_size,
        }

    # ---- NeoForge ----
    if sw == "neoforge":
        grouped = _parse_neoforge_metadata()
        vers = grouped.get(ver, [])
        chosen_loader = loader_version or (vers[0] if vers else "")
        if not chosen_loader:
            raise ValueError(f"No NeoForge builds found for Minecraft {ver}")
        dl_url = f"https://maven.neoforged.net/releases/net/neoforged/neoforge/{chosen_loader}/neoforge-{chosen_loader}-installer.jar"
        inst_jar = TMP_DIR / f"neoforge-{chosen_loader}-installer.jar"
        download_file(dl_url, inst_jar, progress_cb=progress_cb, label=f"NeoForge {chosen_loader} installer")
        _run_java_installer(
            ["java", "-jar", str(inst_jar), "--installServer"],
            cwd=server_dir,
            progress_cb=progress_cb,
            timeout=600,
        )
        inst_jar.unlink(missing_ok=True)
        args_file = _find_unix_args(server_dir, f"libraries/net/neoforged/neoforge/{chosen_loader}/unix_args.txt")
        if not args_file:
            args_file = _find_unix_args(server_dir, "libraries/net/neoforged/neoforge/*/unix_args.txt")
        if not args_file:
            raise RuntimeError("NeoForge installer finished but unix_args.txt was not found")
        return {
            "software": sw,
            "version": ver,
            "loaderVersion": chosen_loader,
            "label": f"NeoForge {chosen_loader} (MC {ver})",
            "launchMode": "args",
            "jarFile": "",
            "argsFile": args_file,
            "size": 0,
        }

    # ---- Forge ----
    if sw == "forge":
        chosen_loader = loader_version
        if not chosen_loader:
            l_data = list_loader_versions("forge", ver)
            if not l_data["loaders"]:
                raise ValueError(f"No Forge versions found for Minecraft {ver}")
            chosen_loader = l_data["loaders"][0]
        full_ver = f"{ver}-{chosen_loader}"
        dl_url = f"https://maven.minecraftforge.net/net/minecraftforge/forge/{full_ver}/forge-{full_ver}-installer.jar"
        inst_jar = TMP_DIR / f"forge-{full_ver}-installer.jar"
        download_file(dl_url, inst_jar, progress_cb=progress_cb, label=f"Forge {full_ver} installer")
        _run_java_installer(
            ["java", "-jar", str(inst_jar), "--installServer"],
            cwd=server_dir,
            progress_cb=progress_cb,
            timeout=600,
        )
        inst_jar.unlink(missing_ok=True)
        # Modern Forge (1.17+) uses unix_args.txt
        args_file = _find_unix_args(server_dir, f"libraries/net/minecraftforge/forge/{full_ver}/unix_args.txt")
        if not args_file:
            args_file = _find_unix_args(server_dir, "libraries/net/minecraftforge/forge/*/unix_args.txt")
        if args_file:
            return {
                "software": sw,
                "version": ver,
                "loaderVersion": chosen_loader,
                "label": f"Forge {full_ver}",
                "launchMode": "args",
                "jarFile": "",
                "argsFile": args_file,
                "size": 0,
            }
        # Legacy Forge (<= 1.16.5) creates forge-<mc>-<forge>.jar
        jars = sorted(server_dir.glob(f"forge-{ver}*.jar"), key=lambda p: p.stat().st_mtime, reverse=True)
        jars = [j for j in jars if "installer" not in j.name]
        if not jars:
            raise RuntimeError("Forge installer finished but neither unix_args.txt nor server jar was found")
        return {
            "software": sw,
            "version": ver,
            "loaderVersion": chosen_loader,
            "label": f"Forge {full_ver}",
            "launchMode": "jar",
            "jarFile": jars[0].name,
            "argsFile": "",
            "size": jars[0].stat().st_size,
        }

    raise ValueError(f"Unsupported software: {software}")
