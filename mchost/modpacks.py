"""Modrinth & CurseForge modpack search, version lookup, and safe server installer."""

from __future__ import annotations

import json
import os
import shutil
import urllib.parse
import zipfile
from pathlib import Path
from typing import Any, Callable

from .config import TMP_DIR
from .downloaders import download_file, fetch_json, install_server_software
from .files import resolve_safe_path

CURSEFORGE_API = "https://api.curseforge.com/v1"
CURSEFORGE_MC_GAME_ID = 432
CURSEFORGE_MODPACK_CLASS_ID = 4471

MODRINTH_API = "https://api.modrinth.com/v2"

CF_LOADER_MAP = {
    1: "forge",
    2: "cauldron",
    3: "liteloader",
    4: "fabric",
    5: "quilt",
    6: "neoforge",
}

CF_LOADER_ID_BY_NAME = {
    "forge": 1,
    "fabric": 4,
    "quilt": 5,
    "neoforge": 6,
}


def _safe_extract_zip(zip_path: Path, dest_dir: Path, prefix: str = "") -> int:
    """Extract files from a zip archive safely, blocking zip-slip and symlinks."""
    dest_resolved = dest_dir.resolve()
    count = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            if prefix:
                if not name.startswith(prefix):
                    continue
                rel = name[len(prefix) :].lstrip("/")
            else:
                rel = name.lstrip("/")
            if not rel or rel.endswith("/"):
                continue
            # Reject absolute paths, traversal, and Unix symlinks
            if os.path.isabs(rel) or ".." in Path(rel).parts or "\x00" in rel:
                continue
            unix_mode = (info.external_attr >> 16) & 0o170000
            if unix_mode == 0o120000:
                continue
            target = (dest_resolved / rel).resolve()
            try:
                target.relative_to(dest_resolved)
            except ValueError:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
            count += 1
    return count


def _strip_single_root_folder(zf: zipfile.ZipFile) -> str:
    """If a server-pack zip wraps everything in one top folder, return that prefix."""
    roots = set()
    for name in zf.namelist():
        cleaned = name.replace("\\", "/").lstrip("/")
        if not cleaned or cleaned.startswith("__MACOSX/"):
            continue
        first = cleaned.split("/", 1)[0]
        if "/" in cleaned:
            roots.add(first + "/")
        else:
            return ""
    return next(iter(roots)) if len(roots) == 1 else ""


# ===================== SEARCH =====================

def search_modrinth(query: str = "", loader: str = "", mc_version: str = "", sort: str = "downloads", limit: int = 18) -> dict[str, Any]:
    facets: list[list[str]] = [["project_type:modpack"]]
    if loader and loader.lower() in ("fabric", "quilt", "forge", "neoforge"):
        facets.append([f"categories:{loader.lower()}"])
    if mc_version:
        facets.append([f"versions:{mc_version}"])
    sort_map = {"downloads": "downloads", "relevance": "relevance", "updated": "updated", "newest": "newest", "follows": "follows"}
    index = sort_map.get(sort, "downloads")
    params = urllib.parse.urlencode(
        {
            "query": query.strip(),
            "facets": json.dumps(facets),
            "index": index,
            "limit": max(1, min(30, limit)),
        }
    )
    data = fetch_json(f"{MODRINTH_API}/search?{params}")
    results = []
    for hit in data.get("hits", []):
        results.append(
            {
                "provider": "modrinth",
                "id": hit.get("project_id", ""),
                "slug": hit.get("slug", ""),
                "title": hit.get("title", ""),
                "author": hit.get("author", ""),
                "description": hit.get("description", ""),
                "iconUrl": hit.get("icon_url", "") or "",
                "downloads": int(hit.get("downloads", 0)),
                "versions": list(hit.get("versions", []))[-8:],
                "loaders": [c for c in hit.get("categories", []) if c in ("fabric", "quilt", "forge", "neoforge")],
                "url": f"https://modrinth.com/modpack/{hit.get('slug', '')}",
            }
        )
    return {"provider": "modrinth", "results": results, "total": int(data.get("total_hits", len(results)))}


def list_modrinth_versions(project_id: str) -> dict[str, Any]:
    pid = urllib.parse.quote(project_id.strip(), safe="")
    data = fetch_json(f"{MODRINTH_API}/project/{pid}/version")
    versions = []
    for v in data[:40]:
        files = v.get("files", [])
        primary = next((f for f in files if f.get("primary")), files[0] if files else {})
        versions.append(
            {
                "id": v.get("id", ""),
                "name": v.get("name") or v.get("version_number", ""),
                "versionNumber": v.get("version_number", ""),
                "gameVersions": v.get("game_versions", []),
                "loaders": v.get("loaders", []),
                "releaseType": v.get("version_type", "release"),
                "date": v.get("date_published", ""),
                "hasServerPack": False,
                "filename": primary.get("filename", ""),
                "size": int(primary.get("size", 0)),
            }
        )
    return {"provider": "modrinth", "projectId": project_id, "versions": versions}


def search_curseforge(
    api_key: str,
    query: str = "",
    loader: str = "",
    mc_version: str = "",
    sort: str = "downloads",
    limit: int = 18,
) -> dict[str, Any]:
    if not api_key:
        raise ValueError("CurseForge API key is required for browsing CurseForge. Add it above or upload a modpack .zip instead.")
    sort_map = {"downloads": 6, "relevance": 1, "updated": 3, "newest": 11, "popularity": 2}
    params: dict[str, Any] = {
        "gameId": CURSEFORGE_MC_GAME_ID,
        "classId": CURSEFORGE_MODPACK_CLASS_ID,
        "searchFilter": query.strip(),
        "sortField": sort_map.get(sort, 6),
        "sortOrder": "desc",
        "pageSize": max(1, min(30, limit)),
    }
    if mc_version:
        params["gameVersion"] = mc_version
    if loader and loader.lower() in CF_LOADER_ID_BY_NAME:
        params["modLoaderType"] = CF_LOADER_ID_BY_NAME[loader.lower()]
    qs = urllib.parse.urlencode(params)
    data = fetch_json(f"{CURSEFORGE_API}/mods/search?{qs}", headers={"x-api-key": api_key})
    results = []
    for mod in data.get("data", []):
        logo = mod.get("logo") or {}
        authors = [a.get("name", "") for a in mod.get("authors", []) if a.get("name")]
        gv_set = []
        loaders = set()
        for idx in mod.get("latestFilesIndexes", []):
            gv = idx.get("gameVersion")
            if gv and gv not in gv_set:
                gv_set.append(gv)
            ml = CF_LOADER_MAP.get(idx.get("modLoader"))
            if ml:
                loaders.add(ml)
        results.append(
            {
                "provider": "curseforge",
                "id": str(mod.get("id", "")),
                "slug": mod.get("slug", ""),
                "title": mod.get("name", ""),
                "author": ", ".join(authors[:2]),
                "description": mod.get("summary", ""),
                "iconUrl": logo.get("thumbnailUrl") or logo.get("url") or "",
                "downloads": int(mod.get("downloadCount", 0)),
                "versions": gv_set[:8],
                "loaders": sorted(loaders),
                "url": (mod.get("links") or {}).get("websiteUrl", ""),
            }
        )
    return {
        "provider": "curseforge",
        "results": results,
        "total": int((data.get("pagination") or {}).get("totalCount", len(results))),
    }


def list_curseforge_versions(api_key: str, project_id: str) -> dict[str, Any]:
    if not api_key:
        raise ValueError("CurseForge API key is required.")
    pid = urllib.parse.quote(str(project_id).strip(), safe="")
    data = fetch_json(f"{CURSEFORGE_API}/mods/{pid}/files?pageSize=40", headers={"x-api-key": api_key})
    rel_map = {1: "release", 2: "beta", 3: "alpha"}
    versions = []
    for f in data.get("data", []):
        if f.get("isServerPack"):
            continue
        gv = f.get("gameVersions", [])
        mc_vers = [x for x in gv if x and x[0].isdigit()]
        loaders = [x.lower() for x in gv if x.lower() in ("forge", "fabric", "quilt", "neoforge")]
        versions.append(
            {
                "id": str(f.get("id", "")),
                "name": f.get("displayName") or f.get("fileName", ""),
                "versionNumber": f.get("fileName", ""),
                "gameVersions": mc_vers,
                "loaders": loaders,
                "releaseType": rel_map.get(f.get("releaseType"), "release"),
                "date": f.get("fileDate", ""),
                "hasServerPack": bool(f.get("serverPackFileId")),
                "serverPackFileId": str(f.get("serverPackFileId") or ""),
                "filename": f.get("fileName", ""),
                "size": int(f.get("fileLength", 0)),
            }
        )
    return {"provider": "curseforge", "projectId": str(project_id), "versions": versions}


# ===================== INSTALLERS =====================

def _detect_server_entrypoint(server_dir: Path) -> dict[str, str]:
    """Detect launchMode/jarFile/argsFile inside an extracted server pack."""
    nf_args = sorted(server_dir.glob("libraries/net/neoforged/neoforge/*/unix_args.txt"))
    if nf_args:
        return {"launchMode": "args", "jarFile": "", "argsFile": nf_args[-1].relative_to(server_dir).as_posix(), "software": "neoforge"}
    fg_args = sorted(server_dir.glob("libraries/net/minecraftforge/forge/*/unix_args.txt"))
    if fg_args:
        return {"launchMode": "args", "jarFile": "", "argsFile": fg_args[-1].relative_to(server_dir).as_posix(), "software": "forge"}
    for preferred in ("fabric-server-launch.jar", "quilt-server-launch.jar", "server.jar"):
        if (server_dir / preferred).is_file():
            sw = "fabric" if "fabric" in preferred else ("quilt" if "quilt" in preferred else "vanilla")
            return {"launchMode": "jar", "jarFile": preferred, "argsFile": "", "software": sw}
    jars = sorted(
        [p for p in server_dir.glob("*.jar") if "installer" not in p.name.lower()],
        key=lambda p: p.stat().st_size,
        reverse=True,
    )
    if jars:
        name = jars[0].name
        sw = "forge" if "forge" in name.lower() else ("fabric" if "fabric" in name.lower() else "paper")
        return {"launchMode": "jar", "jarFile": name, "argsFile": "", "software": sw}
    return {"launchMode": "jar", "jarFile": "server.jar", "argsFile": "", "software": "vanilla"}


def install_mrpack_file(
    mrpack_path: Path,
    server_dir: Path,
    progress_cb: Callable[[int, int, str], None] | None = None,
    pack_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    with zipfile.ZipFile(mrpack_path, "r") as zf:
        if "modrinth.index.json" not in zf.namelist():
            raise ValueError("Invalid .mrpack archive: missing modrinth.index.json")
        index = json.loads(zf.read("modrinth.index.json").decode("utf-8"))

    pack_name = index.get("name") or (pack_meta or {}).get("name") or mrpack_path.stem
    deps = index.get("dependencies") or {}
    mc_version = str(deps.get("minecraft", "")).strip()
    if not mc_version:
        raise ValueError("Modpack is missing Minecraft version in dependencies")

    software = "vanilla"
    loader_version = ""
    if deps.get("fabric-loader"):
        software = "fabric"
        loader_version = str(deps["fabric-loader"])
    elif deps.get("quilt-loader"):
        software = "quilt"
        loader_version = str(deps["quilt-loader"])
    elif deps.get("neoforge"):
        software = "neoforge"
        loader_version = str(deps["neoforge"])
    elif deps.get("forge"):
        software = "forge"
        loader_version = str(deps["forge"])

    if progress_cb:
        progress_cb(0, 0, f"Installing {pack_name}: loader={software} {loader_version or '(latest)'} for MC {mc_version}")

    inst = install_server_software(
        software=software,
        version=mc_version,
        server_dir=server_dir,
        jar_file="server.jar",
        loader_version=loader_version,
        progress_cb=progress_cb,
    )

    files = index.get("files") or []
    server_files = [
        f for f in files if (f.get("env") or {}).get("server", "required") != "unsupported"
    ]
    skipped_client = len(files) - len(server_files)
    if progress_cb:
        progress_cb(0, 0, f"Downloading {len(server_files)} server mods/assets (skipping {skipped_client} client-only)...")

    failed: list[str] = []
    for idx, entry in enumerate(server_files, start=1):
        rel_path = str(entry.get("path", "")).replace("\\", "/").lstrip("/")
        if not rel_path:
            continue
        try:
            dest = resolve_safe_path(server_dir, rel_path)
        except Exception:
            failed.append(rel_path)
            continue
        urls = entry.get("downloads") or []
        hashes = entry.get("hashes") or {}
        if not urls:
            failed.append(rel_path)
            continue
        if progress_cb:
            progress_cb(idx, len(server_files), f"[{idx}/{len(server_files)}] {Path(rel_path).name}")
        ok = False
        for url in urls:
            try:
                download_file(
                    url,
                    dest,
                    expected_sha512=str(hashes.get("sha512", "")),
                    expected_sha1=str(hashes.get("sha1", "")),
                    min_bytes=1,
                    label=Path(rel_path).name,
                )
                ok = True
                break
            except Exception:
                continue
        if not ok:
            failed.append(rel_path)

    if progress_cb:
        progress_cb(0, 0, "Extracting modpack overrides & server-overrides...")
    ov_count = _safe_extract_zip(mrpack_path, server_dir, prefix="overrides/")
    srv_ov_count = _safe_extract_zip(mrpack_path, server_dir, prefix="server-overrides/")
    if progress_cb:
        progress_cb(0, 0, f"Extracted {ov_count + srv_ov_count} override files.")
    if failed and progress_cb:
        progress_cb(0, 0, f"Warning: {len(failed)} file(s) could not be downloaded automatically.")

    return {
        **inst,
        "installedModpack": {
            "provider": (pack_meta or {}).get("provider", "modrinth"),
            "name": pack_name,
            "version": index.get("versionId") or (pack_meta or {}).get("version", ""),
            "minecraft": mc_version,
            "loader": software,
            "loaderVersion": loader_version,
            "modsInstalled": len(server_files) - len(failed),
            "modsFailed": len(failed),
            "clientSkipped": skipped_client,
        },
        "failedFiles": failed[:20],
    }


def install_curseforge_manifest_zip(
    zip_path: Path,
    server_dir: Path,
    api_key: str = "",
    progress_cb: Callable[[int, int, str], None] | None = None,
    pack_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    with zipfile.ZipFile(zip_path, "r") as zf:
        if "manifest.json" not in zf.namelist():
            raise ValueError("Missing manifest.json in CurseForge modpack zip")
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))

    pack_name = manifest.get("name") or (pack_meta or {}).get("name") or zip_path.stem
    mc_obj = manifest.get("minecraft") or {}
    mc_version = str(mc_obj.get("version", "")).strip()
    mod_loaders = mc_obj.get("modLoaders") or []
    primary = next((ml for ml in mod_loaders if ml.get("primary")), mod_loaders[0] if mod_loaders else {})
    ml_id = str(primary.get("id", ""))

    software = "vanilla"
    loader_version = ""
    if "-" in ml_id:
        prefix, lv = ml_id.split("-", 1)
        if prefix in ("forge", "fabric", "quilt", "neoforge"):
            software = prefix
            loader_version = lv

    if progress_cb:
        progress_cb(0, 0, f"Installing {pack_name}: loader={software} {loader_version} for MC {mc_version}")

    inst = install_server_software(
        software=software,
        version=mc_version,
        server_dir=server_dir,
        jar_file="server.jar",
        loader_version=loader_version,
        progress_cb=progress_cb,
    )

    overrides_prefix = str(manifest.get("overrides", "overrides")).strip("/") + "/"
    mods_dir = server_dir / "mods"
    mods_dir.mkdir(parents=True, exist_ok=True)
    cf_files = manifest.get("files") or []
    downloaded = 0
    failed: list[str] = []

    if cf_files and api_key:
        if progress_cb:
            progress_cb(0, 0, f"Downloading {len(cf_files)} mods via CurseForge API...")
        for idx, entry in enumerate(cf_files, start=1):
            pid = entry.get("projectID")
            fid = entry.get("fileID")
            if not pid or not fid:
                continue
            try:
                finfo = fetch_json(
                    f"{CURSEFORGE_API}/mods/{pid}/files/{fid}",
                    headers={"x-api-key": api_key},
                ).get("data") or {}
                dl_url = finfo.get("downloadUrl")
                fname = finfo.get("fileName") or f"mod-{pid}-{fid}.jar"
                if not dl_url:
                    failed.append(f"{fname} (third-party download blocked by author)")
                    continue
                if progress_cb:
                    progress_cb(idx, len(cf_files), f"[{idx}/{len(cf_files)}] {fname}")
                download_file(dl_url, resolve_safe_path(mods_dir, fname), min_bytes=1, label=fname)
                downloaded += 1
            except Exception as exc:
                failed.append(f"project {pid}/file {fid}: {exc}")
    elif cf_files and progress_cb:
        progress_cb(0, 0, f"Note: No CurseForge API key set — skipping automatic download of {len(cf_files)} mods. Add a key in Settings or upload a Server Pack .zip.")

    ov_count = _safe_extract_zip(zip_path, server_dir, prefix=overrides_prefix)
    if progress_cb:
        progress_cb(0, 0, f"Extracted {ov_count} override files.")
    if failed and progress_cb:
        progress_cb(0, 0, f"Warning: {len(failed)} mod(s) must be added manually to mods/.")

    return {
        **inst,
        "installedModpack": {
            "provider": (pack_meta or {}).get("provider", "curseforge"),
            "name": pack_name,
            "version": manifest.get("version") or (pack_meta or {}).get("version", ""),
            "minecraft": mc_version,
            "loader": software,
            "loaderVersion": loader_version,
            "modsInstalled": downloaded,
            "modsFailed": len(failed),
            "clientSkipped": 0,
        },
        "failedFiles": failed[:25],
    }


def install_server_pack_zip(
    zip_path: Path,
    server_dir: Path,
    progress_cb: Callable[[int, int, str], None] | None = None,
    pack_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    with zipfile.ZipFile(zip_path, "r") as zf:
        prefix = _strip_single_root_folder(zf)
    if progress_cb:
        progress_cb(0, 0, f"Extracting server pack archive ({prefix or 'root'})...")
    count = _safe_extract_zip(zip_path, server_dir, prefix=prefix)
    if progress_cb:
        progress_cb(0, 0, f"Extracted {count} files from server pack.")
    detected = _detect_server_entrypoint(server_dir)
    return {
        "software": detected["software"],
        "version": (pack_meta or {}).get("mcVersion", ""),
        "loaderVersion": "",
        "label": f"Server Pack: {(pack_meta or {}).get('name', zip_path.stem)}",
        "launchMode": detected["launchMode"],
        "jarFile": detected["jarFile"],
        "argsFile": detected["argsFile"],
        "size": 0,
        "installedModpack": {
            "provider": (pack_meta or {}).get("provider", "upload"),
            "name": (pack_meta or {}).get("name", zip_path.stem),
            "version": (pack_meta or {}).get("version", ""),
            "minecraft": (pack_meta or {}).get("mcVersion", ""),
            "loader": detected["software"],
            "loaderVersion": "",
            "modsInstalled": count,
            "modsFailed": 0,
            "clientSkipped": 0,
        },
    }


def install_modpack_from_archive(
    archive_path: Path,
    server_dir: Path,
    api_key: str = "",
    progress_cb: Callable[[int, int, str], None] | None = None,
    pack_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    with zipfile.ZipFile(archive_path, "r") as zf:
        names = set(zf.namelist())
    if "modrinth.index.json" in names:
        return install_mrpack_file(archive_path, server_dir, progress_cb=progress_cb, pack_meta=pack_meta)
    if "manifest.json" in names:
        return install_curseforge_manifest_zip(archive_path, server_dir, api_key=api_key, progress_cb=progress_cb, pack_meta=pack_meta)
    return install_server_pack_zip(archive_path, server_dir, progress_cb=progress_cb, pack_meta=pack_meta)


def install_modpack_remote(
    provider: str,
    project_id: str,
    version_id: str,
    server_dir: Path,
    curseforge_key: str = "",
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    prov = provider.lower().strip()

    if prov == "modrinth":
        vid = urllib.parse.quote(version_id.strip(), safe="")
        vdata = fetch_json(f"{MODRINTH_API}/version/{vid}")
        files = vdata.get("files") or []
        primary = next((f for f in files if f.get("primary")), files[0] if files else None)
        if not primary or not primary.get("url"):
            raise ValueError("Could not locate .mrpack download file for this Modrinth version")
        mrpack_path = TMP_DIR / f"modrinth-{version_id}.mrpack"
        try:
            download_file(
                primary["url"],
                mrpack_path,
                progress_cb=progress_cb,
                expected_sha512=(primary.get("hashes") or {}).get("sha512", ""),
                expected_sha1=(primary.get("hashes") or {}).get("sha1", ""),
                min_bytes=100,
                label=primary.get("filename", "modpack.mrpack"),
            )
            return install_mrpack_file(
                mrpack_path,
                server_dir,
                progress_cb=progress_cb,
                pack_meta={"provider": "modrinth", "name": vdata.get("name", ""), "version": vdata.get("version_number", "")},
            )
        finally:
            mrpack_path.unlink(missing_ok=True)

    if prov == "curseforge":
        if not curseforge_key:
            raise ValueError("CurseForge API key is required. Add it in Settings or Modpacks tab.")
        pid = urllib.parse.quote(str(project_id).strip(), safe="")
        fid = urllib.parse.quote(str(version_id).strip(), safe="")
        finfo = fetch_json(f"{CURSEFORGE_API}/mods/{pid}/files/{fid}", headers={"x-api-key": curseforge_key}).get("data") or {}
        if not finfo:
            raise ValueError("CurseForge file metadata not found")
        server_pack_id = finfo.get("serverPackFileId")
        if server_pack_id:
            sp_info = fetch_json(
                f"{CURSEFORGE_API}/mods/{pid}/files/{server_pack_id}",
                headers={"x-api-key": curseforge_key},
            ).get("data") or {}
            sp_url = sp_info.get("downloadUrl")
            if sp_url:
                sp_zip = TMP_DIR / f"cf-server-{server_pack_id}.zip"
                try:
                    if progress_cb:
                        progress_cb(0, 0, f"Found official CurseForge Server Pack: {sp_info.get('fileName', '')}")
                    download_file(sp_url, sp_zip, progress_cb=progress_cb, min_bytes=100, label="server pack")
                    return install_server_pack_zip(
                        sp_zip,
                        server_dir,
                        progress_cb=progress_cb,
                        pack_meta={
                            "provider": "curseforge",
                            "name": finfo.get("displayName", ""),
                            "version": finfo.get("fileName", ""),
                        },
                    )
                finally:
                    sp_zip.unlink(missing_ok=True)

        dl_url = finfo.get("downloadUrl")
        if not dl_url:
            raise ValueError("This CurseForge modpack blocks third-party API downloads. Download its zip in your browser and use 'Upload Modpack (.mrpack / .zip)'.")
        cf_zip = TMP_DIR / f"cf-pack-{fid}.zip"
        try:
            download_file(dl_url, cf_zip, progress_cb=progress_cb, min_bytes=100, label=finfo.get("fileName", "modpack.zip"))
            return install_curseforge_manifest_zip(
                cf_zip,
                server_dir,
                api_key=curseforge_key,
                progress_cb=progress_cb,
                pack_meta={"provider": "curseforge", "name": finfo.get("displayName", ""), "version": finfo.get("fileName", "")},
            )
        finally:
            cf_zip.unlink(missing_ok=True)

    raise ValueError(f"Unsupported modpack provider: {provider}")
