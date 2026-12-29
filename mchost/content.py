"""Manage uploaded mods, plugins, datapacks, custom worlds, and Modrinth addon installs."""

from __future__ import annotations

import json
import os
import re
import shutil
import tarfile
import urllib.parse
import zipfile
from pathlib import Path
from typing import Any

from .config import BACKUPS_DIR, TMP_DIR
from .downloaders import download_file, fetch_json
from .files import FileError, create_backup, resolve_safe_path
from .properties import read_properties

MODRINTH_API = "https://api.modrinth.com/v2"
SAFE_JAR_NAME_RE = re.compile(r"^[A-Za-z0-9._()+\- ]{1,160}\.jar(?:\.disabled)?$")


def get_level_name(server_dir: Path) -> str:
    props = read_properties(server_dir).get("properties", {})
    raw = str(props.get("level-name", "world")).strip()
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", raw).strip("._-")
    return cleaned or "world"


def target_subdir(server_dir: Path, kind: str) -> Path:
    k = kind.lower().strip()
    if k == "mod":
        return server_dir / "mods"
    if k == "plugin":
        return server_dir / "plugins"
    if k == "datapack":
        return server_dir / get_level_name(server_dir) / "datapacks"
    raise FileError(f"Unsupported content kind: {kind}", 400)


def list_installed_content(server_dir: Path) -> dict[str, Any]:
    level_name = get_level_name(server_dir)

    def _scan_dir(d: Path, exts: tuple[str, ...]) -> list[dict[str, Any]]:
        if not d.is_dir():
            return []
        items = []
        for entry in sorted(d.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_file():
                continue
            low = entry.name.lower()
            if not any(low.endswith(ext) for ext in exts):
                continue
            st = entry.stat()
            items.append(
                {
                    "name": entry.name,
                    "size": st.st_size,
                    "modified": int(st.st_mtime * 1000),
                    "enabled": not low.endswith(".disabled"),
                }
            )
        return items

    world_dir = server_dir / level_name
    return {
        "levelName": level_name,
        "worldExists": (world_dir / "level.dat").is_file() or world_dir.is_dir(),
        "mods": _scan_dir(server_dir / "mods", (".jar", ".jar.disabled")),
        "plugins": _scan_dir(server_dir / "plugins", (".jar", ".jar.disabled")),
        "datapacks": _scan_dir(world_dir / "datapacks", (".zip", ".zip.disabled")),
    }


def toggle_addon(server_dir: Path, kind: str, filename: str) -> dict[str, Any]:
    k = kind.lower().strip()
    if k not in ("mod", "plugin", "datapack"):
        raise FileError("Invalid content kind", 400)
    folder = target_subdir(server_dir, k)
    base_name = Path(filename).name
    if base_name != filename or "\x00" in filename:
        raise FileError("Invalid filename", 400)
    src = resolve_safe_path(folder, base_name, must_exist=True)
    if base_name.lower().endswith(".disabled"):
        new_name = base_name[: -len(".disabled")]
        enabled = True
    else:
        new_name = base_name + ".disabled"
        enabled = False
    dest = resolve_safe_path(folder, new_name)
    if dest.exists():
        raise FileError("A file with the toggled name already exists", 409)
    src.rename(dest)
    return {"name": new_name, "enabled": enabled}


def delete_addon(server_dir: Path, kind: str, filename: str) -> None:
    folder = target_subdir(server_dir, kind)
    base_name = Path(filename).name
    if base_name != filename or "\x00" in filename:
        raise FileError("Invalid filename", 400)
    target = resolve_safe_path(folder, base_name, must_exist=True)
    if not target.is_file():
        raise FileError("Not a file", 400)
    target.unlink()


def _detect_zip_root_for_world(zf: zipfile.ZipFile) -> str:
    """Find the folder prefix containing level.dat inside a world zip, if any."""
    candidates = []
    for info in zf.infolist():
        name = info.filename.replace("\\", "/").lstrip("/")
        if name.endswith("/level.dat") or name == "level.dat":
            prefix = "" if name == "level.dat" else name[: -len("level.dat")]
            candidates.append(prefix)
    if candidates:
        candidates.sort(key=len)
        return candidates[0]
    # Fallback: strip single wrapping folder
    roots = set()
    for name in zf.namelist():
        cleaned = name.replace("\\", "/").lstrip("/")
        if not cleaned or cleaned.startswith("__MACOSX/"):
            continue
        if "/" in cleaned:
            roots.add(cleaned.split("/", 1)[0] + "/")
        else:
            return ""
    return next(iter(roots)) if len(roots) == 1 else ""


def install_world_archive(
    archive_path: Path,
    server_dir: Path,
    backup_first: bool = True,
) -> dict[str, Any]:
    """Safely extract a custom world (.zip or .tar.gz) into server-data/<level-name>/."""
    level_name = get_level_name(server_dir)
    world_dir = server_dir / level_name
    low_name = archive_path.name.lower()

    if backup_first and world_dir.exists() and any(world_dir.iterdir()):
        create_backup(server_dir, BACKUPS_DIR, name=f"pre-world-{level_name}")

    # Stage extraction into a temp directory inside TMP_DIR first so a corrupt archive never wipes the existing world
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    stage_dir = TMP_DIR / f"world-stage-{os.getpid()}-{os.urandom(4).hex()}"
    stage_dir.mkdir(parents=True, exist_ok=True)
    extracted = 0
    try:
        stage_resolved = stage_dir.resolve()
        if low_name.endswith(".zip"):
            with zipfile.ZipFile(archive_path, "r") as zf:
                prefix = _detect_zip_root_for_world(zf)
                for info in zf.infolist():
                    name = info.filename.replace("\\", "/")
                    if prefix:
                        if not name.startswith(prefix):
                            continue
                        rel = name[len(prefix) :].lstrip("/")
                    else:
                        rel = name.lstrip("/")
                    if not rel or rel.endswith("/") or rel.startswith("__MACOSX/"):
                        continue
                    if os.path.isabs(rel) or ".." in Path(rel).parts or "\x00" in rel:
                        raise FileError("World archive contains unsafe file paths", 400)
                    unix_mode = (info.external_attr >> 16) & 0o170000
                    if unix_mode == 0o120000:
                        raise FileError("World archive contains unsafe symbolic links", 400)
                    dest = (stage_resolved / rel).resolve()
                    try:
                        dest.relative_to(stage_resolved)
                    except ValueError as exc:
                        raise FileError("World archive contains path traversal", 400) from exc
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as src, open(dest, "wb") as out:
                        shutil.copyfileobj(src, out)
                    extracted += 1
        elif low_name.endswith(".tar.gz") or low_name.endswith(".tgz"):
            with tarfile.open(archive_path, "r:gz") as tar:
                members = tar.getmembers()
                # Detect single root folder containing level.dat
                prefix = ""
                for m in members:
                    norm = m.name.replace("\\", "/").lstrip("./")
                    if norm.endswith("/level.dat"):
                        prefix = norm[: -len("level.dat")]
                        break
                for m in members:
                    if m.issym() or m.islnk() or m.isdev() or m.isfifo():
                        raise FileError("World archive contains unsafe links or special files", 400)
                    if m.isdir():
                        continue
                    norm = m.name.replace("\\", "/").lstrip("./")
                    if prefix:
                        if not norm.startswith(prefix):
                            continue
                        rel = norm[len(prefix) :].lstrip("/")
                    else:
                        rel = norm
                    if not rel:
                        continue
                    if os.path.isabs(rel) or ".." in Path(rel).parts:
                        raise FileError("World archive contains unsafe paths", 400)
                    dest = (stage_resolved / rel).resolve()
                    try:
                        dest.relative_to(stage_resolved)
                    except ValueError as exc:
                        raise FileError("World archive contains path traversal", 400) from exc
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    fobj = tar.extractfile(m)
                    if fobj is None:
                        continue
                    with fobj, open(dest, "wb") as out:
                        shutil.copyfileobj(fobj, out)
                    extracted += 1
        else:
            raise FileError("World archive must be .zip, .tar.gz, or .tgz", 400)

        if extracted == 0:
            raise FileError("No files found inside world archive", 400)

        # Swap into place atomically
        if world_dir.exists():
            shutil.rmtree(world_dir)
        shutil.move(str(stage_dir), str(world_dir))
        has_level_dat = (world_dir / "level.dat").is_file()
        return {
            "levelName": level_name,
            "filesExtracted": extracted,
            "hasLevelDat": has_level_dat,
        }
    finally:
        if stage_dir.exists():
            shutil.rmtree(stage_dir, ignore_errors=True)
        archive_path.unlink(missing_ok=True)


# ===================== MODRINTH ADDON BROWSER (NO API KEY) =====================

def search_modrinth_addons(
    project_type: str = "mod",
    query: str = "",
    loader: str = "",
    mc_version: str = "",
    limit: int = 18,
) -> dict[str, Any]:
    pt = project_type.lower().strip()
    if pt not in ("mod", "plugin", "datapack"):
        raise ValueError("project_type must be mod, plugin, or datapack")
    facets: list[list[str]] = [[f"project_type:{pt}"]]
    if loader and pt in ("mod", "plugin"):
        facets.append([f"categories:{loader.lower().strip()}"])
    if mc_version:
        facets.append([f"versions:{mc_version.strip()}"])
    params = urllib.parse.urlencode(
        {
            "query": query.strip(),
            "facets": json.dumps(facets),
            "index": "downloads",
            "limit": max(1, min(30, limit)),
        }
    )
    data = fetch_json(f"{MODRINTH_API}/search?{params}")
    results = []
    for hit in data.get("hits", []):
        results.append(
            {
                "id": hit.get("project_id", ""),
                "slug": hit.get("slug", ""),
                "title": hit.get("title", ""),
                "author": hit.get("author", ""),
                "description": hit.get("description", ""),
                "iconUrl": hit.get("icon_url", "") or "",
                "downloads": int(hit.get("downloads", 0)),
                "versions": list(hit.get("versions", []))[-6:],
                "loaders": list(hit.get("categories", []))[:5],
                "url": f"https://modrinth.com/{pt}/{hit.get('slug', '')}",
            }
        )
    return {"type": pt, "results": results, "total": int(data.get("total_hits", len(results)))}


def install_modrinth_addon(
    project_id: str,
    kind: str,
    server_dir: Path,
    mc_version: str = "",
    loader: str = "",
) -> dict[str, Any]:
    k = kind.lower().strip()
    if k not in ("mod", "plugin", "datapack"):
        raise ValueError("kind must be mod, plugin, or datapack")
    pid = urllib.parse.quote(project_id.strip(), safe="")
    qs_dict: dict[str, str] = {}
    if mc_version.strip():
        qs_dict["game_versions"] = json.dumps([mc_version.strip()])
    if loader.strip() and k != "datapack":
        qs_dict["loaders"] = json.dumps([loader.strip().lower()])
    qs = f"?{urllib.parse.urlencode(qs_dict)}" if qs_dict else ""
    versions = fetch_json(f"{MODRINTH_API}/project/{pid}/version{qs}")
    if not versions and qs:
        # Fallback without strict loader/version filter
        versions = fetch_json(f"{MODRINTH_API}/project/{pid}/version")
    if not isinstance(versions, list) or not versions:
        raise ValueError("No compatible download versions found on Modrinth")

    chosen = versions[0]
    files = chosen.get("files") or []
    primary = next((f for f in files if f.get("primary")), files[0] if files else None)
    if not primary or not primary.get("url"):
        raise ValueError("No downloadable file found for this Modrinth project")

    folder = target_subdir(server_dir, k)
    folder.mkdir(parents=True, exist_ok=True)
    raw_name = Path(str(primary.get("filename", "addon.jar"))).name
    dest = resolve_safe_path(folder, raw_name)
    hashes = primary.get("hashes") or {}
    size = download_file(
        str(primary["url"]),
        dest,
        expected_sha512=str(hashes.get("sha512", "")),
        expected_sha1=str(hashes.get("sha1", "")),
        min_bytes=100,
        label=raw_name,
    )
    return {
        "kind": k,
        "filename": raw_name,
        "version": chosen.get("version_number", ""),
        "size": size,
        "destination": str(dest.relative_to(server_dir)),
    }


GEYSER_TARGETS: dict[str, dict[str, str]] = {
    "spigot": {
        "kind": "plugin",
        "geyser": "Geyser-Spigot.jar",
        "floodgate": "floodgate-spigot.jar",
    },
    "fabric": {
        "kind": "mod",
        "geyser": "Geyser-Fabric.jar",
        "floodgate": "floodgate-fabric.jar",
    },
    "velocity": {
        "kind": "plugin",
        "geyser": "Geyser-Velocity.jar",
        "floodgate": "floodgate-velocity.jar",
    },
    "bungeecord": {
        "kind": "plugin",
        "geyser": "Geyser-BungeeCord.jar",
        "floodgate": "floodgate-bungee.jar",
    },
}

SOFTWARE_TO_GEYSER = {
    "paper": "spigot",
    "purpur": "spigot",
    "pufferfish": "spigot",
    "spigot": "spigot",
    "craftbukkit": "spigot",
    "fabric": "fabric",
    "velocity": "velocity",
    "bungeecord": "bungeecord",
    "waterfall": "bungeecord",
}


def install_geyser_crossplay(
    server_dir: Path,
    software: str = "paper",
    include_floodgate: bool = True,
) -> dict[str, Any]:
    """Download Geyser (+ optional Floodgate) for Bedrock crossplay."""
    sw = software.lower().strip()
    platform = sw if sw in GEYSER_TARGETS else SOFTWARE_TO_GEYSER.get(sw, "")
    if not platform:
        raise ValueError(
            f"GeyserMC does not have a direct build for '{software}'. Use Paper/Purpur/Spigot, Fabric, Velocity, or BungeeCord."
        )
    spec = GEYSER_TARGETS[platform]
    folder = target_subdir(server_dir, spec["kind"])
    folder.mkdir(parents=True, exist_ok=True)

    installed: list[str] = []
    g_name = spec["geyser"]
    g_url = f"https://download.geysermc.org/v2/projects/geyser/versions/latest/builds/latest/downloads/{g_name}"
    download_file(g_url, resolve_safe_path(folder, g_name), min_bytes=50_000, label=g_name)
    installed.append(g_name)

    if include_floodgate:
        f_name = spec["floodgate"]
        f_url = f"https://download.geysermc.org/v2/projects/floodgate/versions/latest/builds/latest/downloads/{f_name}"
        download_file(f_url, resolve_safe_path(folder, f_name), min_bytes=50_000, label=f_name)
        installed.append(f_name)

    return {
        "platform": platform,
        "kind": spec["kind"],
        "installed": installed,
        "folder": str(folder.relative_to(server_dir)),
    }
