"""Read and write Minecraft server.properties files."""

from __future__ import annotations

from pathlib import Path
from typing import Any

DEFAULT_PROPERTIES: dict[str, str] = {
    "motd": "A Minecraft Server hosted on GitHub Codespaces",
    "server-port": "25565",
    "max-players": "20",
    "gamemode": "survival",
    "difficulty": "normal",
    "online-mode": "true",
    "pvp": "true",
    "white-list": "false",
    "enforce-whitelist": "false",
    "allow-flight": "false",
    "allow-nether": "true",
    "spawn-protection": "16",
    "view-distance": "10",
    "simulation-distance": "8",
    "level-name": "world",
    "level-seed": "",
    "hardcore": "false",
    "enable-command-block": "false",
    "enable-rcon": "false",
}


def read_properties(server_dir: Path) -> dict[str, Any]:
    path = server_dir / "server.properties"
    props = dict(DEFAULT_PROPERTIES)
    raw = ""
    exists = path.exists()
    if exists:
        raw = path.read_text(encoding="utf-8", errors="replace")
        for line in raw.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if "=" in stripped:
                key, value = stripped.split("=", 1)
                props[key.strip()] = value
    return {"exists": exists, "properties": props, "raw": raw}


def write_properties(server_dir: Path, updates: dict[str, str]) -> dict[str, Any]:
    server_dir.mkdir(parents=True, exist_ok=True)
    path = server_dir / "server.properties"
    sanitized: dict[str, str] = {}
    for k, v in updates.items():
        key = str(k).strip().replace("\n", "").replace("\r", "").replace("=", "")
        if not key or key.startswith("#"):
            continue
        val = str(v).replace("\n", "").replace("\r", "")
        sanitized[key] = val

    lines: list[str] = []
    seen: set[str] = set()
    if path.exists():
        existing = path.read_text(encoding="utf-8", errors="replace").splitlines()
        for line in existing:
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                lines.append(line)
                continue
            key = stripped.split("=", 1)[0].strip()
            if key in sanitized:
                lines.append(f"{key}={sanitized[key]}")
                seen.add(key)
            else:
                lines.append(line)
    else:
        lines.append("# Minecraft server properties")
        lines.append("# Managed by MCHOST")

    for key, val in sanitized.items():
        if key not in seen:
            lines.append(f"{key}={val}")

    tmp = path.with_suffix(".properties.tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tmp.replace(path)
    return read_properties(server_dir)


def write_raw_properties(server_dir: Path, raw_text: str) -> dict[str, Any]:
    server_dir.mkdir(parents=True, exist_ok=True)
    path = server_dir / "server.properties"
    tmp = path.with_suffix(".properties.tmp")
    tmp.write_text(raw_text.replace("\r\n", "\n"), encoding="utf-8")
    tmp.replace(path)
    return read_properties(server_dir)
