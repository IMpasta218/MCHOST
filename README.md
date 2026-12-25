# MCHOST

A lightweight, **Pterodactyl-style web control panel** built specifically for running Minecraft servers inside **GitHub Codespaces** (or any Linux machine with Python 3 and Java 21).

> **Why not official Pterodactyl Panel + Wings?**
> Official Pterodactyl requires a full multi-service stack (PHP/Laravel + MariaDB + Redis + Nginx) plus the **Wings** daemon with privileged Docker-in-Docker and cgroup control. GitHub Codespaces containers are single unprivileged dev containers, so MCHOST recreates the familiar **Pterodactyl UI & workflow** using a tiny zero-dependency Python 3 + Server-Sent Events (SSE) backend (~20 MB RAM), leaving almost all of your Codespace memory for Minecraft.

## Features

- **Console** — Real-time streaming terminal with ANSI colors, search/filter, timestamps toggle, auto-scroll, command history (↑/↓), power controls (`Start` / `Restart` / `Stop` / `Kill`), live CPU/Memory SVG sparkline charts, and quick server info tiles.
- **Software, Proxies & Modloaders** — Install directly from official APIs or BuildTools:
  - **Plugin Servers:** **Paper** (`fill.papermc.io/v3` + SHA-256), **Purpur**, **Pufferfish**, **Folia** (multithreaded), **Spigot** (official BuildTools), and **CraftBukkit** (official BuildTools)
  - **Modloaders:** **Fabric**, **Quilt**, **NeoForge**, and **Forge** — with live Minecraft version + loader version pickers and automatic `@libraries/.../unix_args.txt` launching for modern Forge/NeoForge
  - **Proxies:** **Velocity**, **BungeeCord**, and **Waterfall** (legacy)
  - **Vanilla:** Official Mojang server JARs (with SHA-1 verification)
- **Modpacks (Modrinth & CurseForge + Local Upload)** —
  - Browse, search, pick versions, and install **Modrinth** `.mrpack` modpacks with **no API key** (auto-installs required modloader, downloads server-compatible mods with SHA-512/SHA-1 checks, extracts `overrides/` and `server-overrides/`).
  - Browse and install **CurseForge** modpacks (using a free CurseForge API key saved in Settings or `CURSEFORGE_API_KEY`; automatically prefers official server packs when available, or installs from `manifest.json`).
  - Upload any local **`.mrpack`**, CurseForge **`manifest.json` `.zip`**, or pre-built **server pack `.zip`** directly without needing any API key.
- **File Manager** — Sandboxed browser for `server-data/` with built-in code editor (`Ctrl+S`), drag-and-drop uploads, new file/folder, rename, download, and delete.
- **Schedules** — Recurring interval tasks (`save-all`, console command, backup, or restart).
- **Backups (Local + GitHub Releases)** — Compressed `.tar.gz` snapshots stored in `.panel-data/backups/` with safe validated restore, download, and delete, **plus** one-click **GitHub Releases backups** (up to 2 GB per archive — use a **private** repo like `owner/mc-backups` so player/world data stays private!).
- **Persistent Software Picker & Wipe/Rebuild** — The Console's Software Picker stays accessible even after installation (collapsible), letting you switch software, or wipe `server-data/` (with optional automatic backup first) and create a brand-new server anytime.
- **Network & Tunnel** — Built-in optional **playit.gg** tunnel agent installer/controller so players outside Codespaces can actually join your server.
- **Startup** — Interactive JVM command preview, memory allocation sliders/inputs, Aikar's G1GC flags toggle, custom JVM flags, auto-restart on crash, and EULA tracking.
- **Settings** — Visual + raw `server.properties` editor, quick player actions (`op`, `deop`, `whitelist`, `kick`, `ban`), optional panel password protection, and typed-confirmation Danger Zone resets.

## Quick Start in GitHub Codespaces

1. Click **Code → Codespaces → Create codespace on main**.
2. Once the Codespace opens, MCHOST automatically installs nothing (zero external dependencies!), starts in the background on port **8080**, and opens the **MCHOST Panel** preview.
3. In the **Console** tab, pick your **Server Software**, **Minecraft Version**, **RAM**, accept the **Minecraft EULA**, and click **Install Server**.
4. Click **Start**.
5. To let friends join from outside GitHub Codespaces, open the **Network** tab, click **Install playit.gg**, click **Start Tunnel**, claim the link in your browser, and copy your public `*.joinmc.link` address.

If the panel isn't running yet, launch it manually:

```bash
bash scripts/start.sh
```

Or run on a custom port with a password:

```bash
MCHOST_PORT=8080 MCHOST_PASSWORD="your-strong-password" bash scripts/start.sh
```

## Public Panel & Always-On Start Launcher

- **Public Panel (port `8080`):** `.devcontainer/devcontainer.json` forwards port `8080` with `"visibility": "public"`. To prevent strangers from controlling your server, MCHOST **automatically generates a strong password on first boot** inside GitHub Codespaces and saves it to `.panel-data/ADMIN_PASSWORD.txt` (or set `MCHOST_PASSWORD` as a **GitHub Codespaces Secret** to choose your own).
- **Always-On Launcher (`docs/` → GitHub Pages):** Because the panel inside a Codespace goes offline whenever the Codespace stops, `docs/` contains a static launcher page with a **Start Codespace & Server** button **plus an interactive Software Picker & Auto-Install panel** (Paper, Purpur, Pufferfish, Folia, Spigot, CraftBukkit, Fabric, Quilt, NeoForge, Forge, Velocity, BungeeCord, Waterfall, Vanilla) that stays online 24/7 via `.github/workflows/pages.yml`.
  - **Auto-install into Codespace:** Pick your software, version, optional loader version, RAM, and EULA on the launcher website — clicking **Start & Auto-Install** wakes the Codespace and opens the panel with `?autoinstall=1&...`, which automatically installs (and optionally starts) that server right after sign-in (with a confirmation prompt if another server is already installed).
  - **Without a token:** Opens/creates your Codespace directly on GitHub.
  - **With your own `codespace`-scoped GitHub token (stored only in your browser's `localStorage`, never committed):** Starts the Codespace directly via `api.github.com`, waits for it to come online, and opens the panel with `?autostart=1` to launch Minecraft automatically.
  - You can also enable **Auto-start Minecraft server when Codespace boots** under **Startup** (or set `MCHOST_AUTOSTART_MC=1`).
  - *Note:* On GitHub Free, GitHub Pages requires the repository to be **public** (Settings → General → Danger Zone → Change visibility, then enable Settings → Pages → Source: **GitHub Actions**).

## Important Limitations on GitHub Codespaces

- **No direct raw TCP port forwarding:** GitHub Codespaces port forwarding only exposes HTTP/HTTPS web URLs (`*.app.github.dev`), so friends cannot join `25565` directly through Codespaces. You need a tunnel like **playit.gg** (included in the Network tab).
- **Idle timeouts & ephemeral usage:** Codespaces automatically stop after inactivity (30 minutes default, configurable up to 4 hours) and free accounts have limited monthly core-hours. Always save/back up your world regularly.
- **Terms of Service:** GitHub Codespaces is intended for development, testing, and short-lived demos — do not use it as a permanent always-on production game host.
- **Never commit GitHub tokens:** Always keep your `MCHOST_PASSWORD` in Codespaces Secrets and any personal `codespace` token strictly in your browser.

## Architecture

```text
MCHOST/
├── .devcontainer/devcontainer.json   # Java 21 + Python 3.12 + port 8080 auto-launch
├── scripts/start.sh                  # Launcher script
├── mchost/                           # Zero-dependency Python stdlib backend
│   ├── server.py                     # Threading HTTP server + SSE event bus + REST API
│   ├── minecraft.py                  # Server process lifecycle, log parser, JVM args
│   ├── downloaders.py                # Paper v3 / Purpur / Fabric / Vanilla downloaders
│   ├── files.py                      # Sandboxed file manager & safe tar.gz backups
│   ├── properties.py                 # server.properties parser & serializer
│   ├── playit.py                     # Optional playit.gg tunnel helper
│   ├── scheduler.py                  # Interval task runner
│   ├── system.py                     # /proc CPU, RAM, disk, Java & Codespaces stats
│   └── config.py                     # Persistent config & PBKDF2/HMAC auth
└── public/                           # Zero-build Pterodactyl-inspired web UI
    ├── index.html
    ├── styles.css
    └── app.js
```

## Security Notes

- **Zero shell execution:** Java and `playit` are launched directly via `subprocess.Popen(..., shell=False)`.
- **Path confinement:** All file manager and backup operations enforce canonical `relative_to` containment and reject symlink/hardlink/`..` tar entries.
- **Host allowlisting:** Server JAR downloads only permit HTTPS requests to official PaperMC, PurpurMC, Mojang, and FabricMC hosts.
- **XSS protection:** Console output (including ANSI colors), filenames, and metadata are rendered with safe DOM text nodes rather than raw HTML interpolation.
- **Optional authentication:** Setting a password enables PBKDF2-HMAC-SHA256 verification and `HttpOnly; SameSite=Lax` HMAC-signed session cookies across all API routes and the SSE stream.

## License

Provided as-is for personal and educational use. Minecraft is a trademark of Mojang AB / Microsoft.
