"""Sandboxed file manager and safe .tar.gz backup utilities."""

from __future__ import annotations

import os
import re
import secrets
import shutil
import tarfile
import time
from pathlib import Path
from typing import Any

MAX_EDIT_BYTES = 2 * 1024 * 1024  # 2 MiB text editor limit
MAX_UPLOAD_BYTES = 512 * 1024 * 1024  # 512 MiB upload limit
BACKUP_ID_RE = re.compile(r"^[a-zA-Z0-9._-]{1,120}\.tar\.gz$")


class FileError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def resolve_safe_path(base_dir: Path, rel_path: str, must_exist: bool = False) -> Path:
    """Resolve rel_path strictly inside base_dir, blocking traversal & escaping symlinks."""
    if "\x00" in rel_path:
        raise FileError("Invalid path", 400)
    cleaned = rel_path.replace("\\", "/").lstrip("/")
    if cleaned in ("", "."):
        return base_dir.resolve()

    base_resolved = base_dir.resolve()
    candidate = (base_resolved / cleaned).resolve()
    try:
        candidate.relative_to(base_resolved)
    except ValueError as exc:
        raise FileError("Path escapes server directory", 403) from exc

    if must_exist and not candidate.exists():
        raise FileError("File or directory not found", 404)
    return candidate


def _rel_str(base_dir: Path, target: Path) -> str:
    rel = target.resolve().relative_to(base_dir.resolve())
    return "" if str(rel) == "." else rel.as_posix()


def list_directory(base_dir: Path, rel_path: str = "") -> dict[str, Any]:
    target = resolve_safe_path(base_dir, rel_path, must_exist=True)
    if not target.is_dir():
        raise FileError("Not a directory", 400)
    items: list[dict[str, Any]] = []
    for entry in os.scandir(target):
        try:
            st = entry.stat(follow_symlinks=False)
            is_dir = entry.is_dir(follow_symlinks=False)
            is_symlink = entry.is_symlink()
            items.append(
                {
                    "name": entry.name,
                    "path": _rel_str(base_dir, target / entry.name),
                    "isDir": is_dir,
                    "isSymlink": is_symlink,
                    "size": 0 if is_dir else st.st_size,
                    "modified": int(st.st_mtime * 1000),
                }
            )
        except OSError:
            continue
    items.sort(key=lambda x: (not x["isDir"], x["name"].lower()))
    return {"path": _rel_str(base_dir, target), "items": items}


def read_text_file(base_dir: Path, rel_path: str) -> dict[str, Any]:
    target = resolve_safe_path(base_dir, rel_path, must_exist=True)
    if not target.is_file():
        raise FileError("Not a file", 400)
    size = target.stat().st_size
    if size > MAX_EDIT_BYTES:
        raise FileError("File is too large for the built-in editor (max 2 MiB)", 413)
    data = target.read_bytes()
    if b"\x00" in data[:4096]:
        raise FileError("Binary files cannot be edited as text", 415)
    return {
        "path": _rel_str(base_dir, target),
        "name": target.name,
        "size": size,
        "content": data.decode("utf-8", errors="replace"),
    }


def write_text_file(base_dir: Path, rel_path: str, content: str) -> dict[str, Any]:
    if not rel_path.strip():
        raise FileError("File path is required", 400)
    target = resolve_safe_path(base_dir, rel_path)
    encoded = content.encode("utf-8")
    if len(encoded) > MAX_EDIT_BYTES:
        raise FileError("Content exceeds 2 MiB editor limit", 413)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{secrets.token_hex(4)}.tmp")
    tmp.write_bytes(encoded)
    os.replace(tmp, target)
    return {"path": _rel_str(base_dir, target), "size": len(encoded)}


def make_directory(base_dir: Path, rel_path: str) -> dict[str, Any]:
    if not rel_path.strip():
        raise FileError("Directory name is required", 400)
    target = resolve_safe_path(base_dir, rel_path)
    if target.exists():
        raise FileError("A file or folder with that name already exists", 409)
    target.mkdir(parents=True, exist_ok=False)
    return {"path": _rel_str(base_dir, target)}


def rename_entry(base_dir: Path, src_rel: str, dest_rel: str) -> dict[str, Any]:
    src = resolve_safe_path(base_dir, src_rel, must_exist=True)
    dest = resolve_safe_path(base_dir, dest_rel)
    if src == base_dir.resolve() or dest == base_dir.resolve():
        raise FileError("Cannot rename server root directory", 400)
    if dest.exists():
        raise FileError("Destination already exists", 409)
    dest.parent.mkdir(parents=True, exist_ok=True)
    src.rename(dest)
    return {"path": _rel_str(base_dir, dest)}


def delete_entry(base_dir: Path, rel_path: str) -> None:
    target = resolve_safe_path(base_dir, rel_path, must_exist=True)
    if target == base_dir.resolve():
        raise FileError("Cannot delete server root directory", 400)
    if target.is_symlink() or target.is_file():
        target.unlink()
    else:
        shutil.rmtree(target)


def save_uploaded_stream(base_dir: Path, rel_path: str, stream: Any, content_length: int) -> dict[str, Any]:
    if not rel_path.strip():
        raise FileError("Upload path is required", 400)
    if content_length < 0 or content_length > MAX_UPLOAD_BYTES:
        raise FileError("File exceeds maximum upload size (512 MiB)", 413)
    target = resolve_safe_path(base_dir, rel_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{secrets.token_hex(4)}.upload")
    remaining = content_length
    written = 0
    try:
        with open(tmp, "wb") as out:
            while remaining > 0:
                chunk = stream.read(min(65536, remaining))
                if not chunk:
                    break
                out.write(chunk)
                remaining -= len(chunk)
                written += len(chunk)
        os.replace(tmp, target)
    except Exception:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        raise
    return {"path": _rel_str(base_dir, target), "size": written}


def _safe_backup_filename(name: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", name.strip()).strip("-")[:48] or "backup"
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    return f"{slug}-{stamp}-{secrets.token_hex(3)}.tar.gz"


def create_backup(server_dir: Path, backups_dir: Path, name: str = "") -> dict[str, Any]:
    backups_dir.mkdir(parents=True, exist_ok=True)
    if not server_dir.exists() or not any(server_dir.iterdir()):
        raise FileError("Server directory is empty — nothing to back up", 400)
    filename = _safe_backup_filename(name or "world")
    archive_path = backups_dir / filename
    tmp_path = backups_dir / f".{filename}.tmp"
    try:
        with tarfile.open(tmp_path, "w:gz") as tar:
            for item in sorted(server_dir.iterdir()):
                if item.name.endswith(".tmp") or item.name.endswith(".upload"):
                    continue
                tar.add(item, arcname=item.name)
        os.replace(tmp_path, archive_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    size = archive_path.stat().st_size
    return {
        "id": filename,
        "name": name.strip() or filename.removesuffix(".tar.gz"),
        "filename": filename,
        "size": size,
        "createdAt": int(time.time() * 1000),
    }


def resolve_backup_file(backups_dir: Path, backup_id: str) -> Path:
    if not BACKUP_ID_RE.match(backup_id):
        raise FileError("Invalid backup identifier", 400)
    path = (backups_dir / backup_id).resolve()
    try:
        path.relative_to(backups_dir.resolve())
    except ValueError as exc:
        raise FileError("Invalid backup path", 403) from exc
    if not path.is_file():
        raise FileError("Backup not found", 404)
    return path


def restore_backup(server_dir: Path, backups_dir: Path, backup_id: str) -> None:
    archive_path = resolve_backup_file(backups_dir, backup_id)
    with tarfile.open(archive_path, "r:gz") as tar:
        members = tar.getmembers()
        # Validate every member before modifying disk
        base = server_dir.resolve()
        for member in members:
            if member.issym() or member.islnk():
                raise FileError("Backup contains unsafe symbolic or hard links", 400)
            if member.isdev() or member.isfifo():
                raise FileError("Backup contains unsafe special files", 400)
            if os.path.isabs(member.name) or ".." in Path(member.name).parts:
                raise FileError("Backup contains unsafe file paths", 400)
            target = (base / member.name).resolve()
            try:
                target.relative_to(base)
            except ValueError as exc:
                raise FileError("Backup contains unsafe path traversal", 400) from exc

        # Wipe current server directory contents and extract safely
        server_dir.mkdir(parents=True, exist_ok=True)
        for child in server_dir.iterdir():
            if child.is_symlink() or child.is_file():
                child.unlink()
            else:
                shutil.rmtree(child)
        for member in members:
            tar.extract(member, path=base, set_attrs=False)


def reset_world_dirs(server_dir: Path) -> list[str]:
    removed: list[str] = []
    if not server_dir.exists():
        return removed
    for name in ("world", "world_nether", "world_the_end"):
        target = server_dir / name
        if target.exists() and target.is_dir():
            shutil.rmtree(target)
            removed.append(name)
    return removed


def wipe_server_dir(server_dir: Path) -> None:
    if not server_dir.exists():
        return
    for child in server_dir.iterdir():
        if child.is_symlink() or child.is_file():
            child.unlink()
        else:
            shutil.rmtree(child)
