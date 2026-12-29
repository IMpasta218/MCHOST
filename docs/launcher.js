(() => {
  "use strict";

  const STORAGE_KEY = "mchost_launcher_cfg_v1";
  const SW_STORAGE_KEY = "mchost_launcher_sw_v1";
  const $ = (id) => document.getElementById(id);

  const SOFTWARE_CATALOG = [
    { id: "paper", name: "Paper", category: "plugins", tag: "Recommended", tagCls: "rec", desc: "Fast Spigot/Bukkit fork for plugins.", hasLoader: false, buildTools: false },
    { id: "purpur", name: "Purpur", category: "plugins", tag: "Plugins", tagCls: "", desc: "Paper fork with extra gameplay tweaks.", hasLoader: false, buildTools: false },
    { id: "pufferfish", name: "Pufferfish", category: "plugins", tag: "Performance", tagCls: "", desc: "Optimized Paper fork for more players.", hasLoader: false, buildTools: false },
    { id: "folia", name: "Folia", category: "plugins", tag: "Multithread", tagCls: "", desc: "Regionized multithreaded Paper server.", hasLoader: false, buildTools: false },
    { id: "spigot", name: "Spigot", category: "plugins", tag: "BuildTools", tagCls: "warn", desc: "Classic Bukkit fork built from source.", hasLoader: false, buildTools: true },
    { id: "craftbukkit", name: "CraftBukkit", category: "plugins", tag: "BuildTools", tagCls: "warn", desc: "Original Bukkit built via BuildTools.", hasLoader: false, buildTools: true },
    { id: "fabric", name: "Fabric", category: "modloaders", tag: "Mods", tagCls: "mod", desc: "Lightweight modern modloader.", hasLoader: true, buildTools: false },
    { id: "quilt", name: "Quilt", category: "modloaders", tag: "Mods", tagCls: "mod", desc: "Modern Fabric-compatible modloader.", hasLoader: true, buildTools: false },
    { id: "neoforge", name: "NeoForge", category: "modloaders", tag: "Mods", tagCls: "mod", desc: "Next-gen Forge for MC 1.20.2+.", hasLoader: true, buildTools: false },
    { id: "forge", name: "Forge", category: "modloaders", tag: "Mods", tagCls: "mod", desc: "Classic modloader for legacy & modern.", hasLoader: true, buildTools: false },
    { id: "velocity", name: "Velocity", category: "proxies", tag: "Proxy", tagCls: "", desc: "Modern, fast proxy by PaperMC.", hasLoader: false, buildTools: false },
    { id: "bungeecord", name: "BungeeCord", category: "proxies", tag: "Proxy", tagCls: "", desc: "Classic SpigotMC network proxy.", hasLoader: false, buildTools: false },
    { id: "waterfall", name: "Waterfall", category: "proxies", tag: "Legacy", tagCls: "", desc: "Legacy BungeeCord fork (archived).", hasLoader: false, buildTools: false },
    { id: "vanilla", name: "Vanilla", category: "vanilla", tag: "Official", tagCls: "", desc: "Unmodified Mojang Java server.", hasLoader: false, buildTools: false },
  ];

  const FALLBACK_VERSIONS = [
    "1.21.4", "1.21.3", "1.21.1", "1.20.6", "1.20.4", "1.20.1", "1.19.4", "1.18.2", "1.16.5", "1.12.2",
  ];

  let pollTimer = null;
  let elapsedTimer = null;
  let startedAt = 0;
  let activeCategory = "all";
  let pickerMode = "software"; // software | modpack
  let mpSearched = false;
  let selectedModpack = { id: "", title: "", versionId: "", versionLabel: "" };
  let swCfg = loadSwCfg();

  function loadCfg() {
    try { return JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}"); } catch { return {}; }
  }
  function saveCfg(cfg) {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(cfg));
  }
  function loadSwCfg() {
    try {
      const parsed = JSON.parse(localStorage.getItem(SW_STORAGE_KEY) || "{}");
      return {
        software: parsed.software || "paper",
        version: parsed.version || "1.21.4",
        customVersion: parsed.customVersion || "",
        loaderVersion: parsed.loaderVersion || "",
        ram: Number(parsed.ram) || 4096,
        includeInstall: parsed.includeInstall !== false,
        autoStart: parsed.autoStart !== false,
        wipe: Boolean(parsed.wipe),
        eula: Boolean(parsed.eula),
      };
    } catch {
      return { software: "paper", version: "1.21.4", customVersion: "", loaderVersion: "", ram: 4096, includeInstall: true, autoStart: true, wipe: false, eula: false };
    }
  }
  function saveSwCfg() {
    localStorage.setItem(SW_STORAGE_KEY, JSON.stringify(swCfg));
    updatePlanPreview();
  }

  function log(msg) {
    const el = $("launcher-log");
    el.classList.remove("hidden");
    const ts = new Date().toLocaleTimeString();
    el.textContent += `[${ts}] ${msg}\n`;
    el.scrollTop = el.scrollHeight;
  }

  function setStatus(kind, text) {
    $("cs-status-pill").className = `status-pill ${kind}`;
    $("cs-status-text").textContent = text;
  }

  function startElapsed() {
    stopElapsed();
    startedAt = Date.now();
    $("cs-timer").classList.remove("hidden");
    $("cs-timer").textContent = "0s";
    elapsedTimer = setInterval(() => {
      const s = Math.floor((Date.now() - startedAt) / 1000);
      $("cs-timer").textContent = `${s}s`;
    }, 1000);
  }
  function stopElapsed() {
    if (elapsedTimer) { clearInterval(elapsedTimer); elapsedTimer = null; }
  }
  function stopPolling() {
    if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  }

  function chosenVersion() {
    return (swCfg.customVersion || swCfg.version || "1.21.4").trim();
  }

  function panelUrlFor(name, port, includeInstallOverride = null) {
    const base = `https://${name}-${port || 8080}.app.github.dev`;
    const withInstall = includeInstallOverride !== null
      ? includeInstallOverride
      : (swCfg.includeInstall && swCfg.eula);
    const params = new URLSearchParams();
    if (withInstall && pickerMode === "modpack" && selectedModpack.id && selectedModpack.versionId) {
      params.set("automodpack", "1");
      params.set("provider", "modrinth");
      params.set("project", selectedModpack.id);
      params.set("version", selectedModpack.versionId);
      params.set("ram", String(swCfg.ram || 4096));
      if (swCfg.eula) params.set("eula", "1");
      if (swCfg.autoStart) params.set("autostart", "1");
    } else if (withInstall) {
      params.set("autoinstall", "1");
      params.set("software", swCfg.software);
      params.set("version", chosenVersion());
      if (swCfg.loaderVersion.trim()) params.set("loader", swCfg.loaderVersion.trim());
      params.set("ram", String(swCfg.ram || 4096));
      if (swCfg.eula) params.set("eula", "1");
      if (swCfg.autoStart) params.set("autostart", "1");
      if (swCfg.wipe) params.set("wipe", "1");
    } else if (swCfg.autoStart) {
      params.set("autostart", "1");
    }
    const qs = params.toString();
    return qs ? `${base}/?${qs}` : base;
  }

  function updatePlanPreview() {
    const cfg = readFormCfg();
    const previewEl = $("install-url-preview");
    if (pickerMode === "modpack") {
      if (selectedModpack.id) {
        $("sw-plan-badge").textContent = `Modpack: ${selectedModpack.title} · ${swCfg.ram} MB`;
      } else {
        $("sw-plan-badge").textContent = `Pick a Modrinth Modpack · ${swCfg.ram} MB`;
      }
      if (cfg.codespace && selectedModpack.id && selectedModpack.versionId) {
        previewEl.textContent = panelUrlFor(cfg.codespace, cfg.port, true);
        $("btn-open-panel").href = panelUrlFor(cfg.codespace, cfg.port);
      } else {
        previewEl.textContent = "Search and select a Modrinth modpack above to preview its auto-install link.";
      }
      return;
    }

    const item = SOFTWARE_CATALOG.find((x) => x.id === swCfg.software) || SOFTWARE_CATALOG[0];
    const ver = chosenVersion();
    $("sw-plan-badge").textContent = `${item.name} · ${ver} · ${swCfg.ram} MB`;
    $("sw-ram-label").textContent = `${swCfg.ram} MB`;
    $("sw-ram-range").value = String(swCfg.ram);
    $("launcher-buildtools-note").classList.toggle("hidden", !item.buildTools);
    $("sw-loader-field").classList.toggle("hidden", !item.hasLoader);

    if (cfg.codespace) {
      previewEl.textContent = panelUrlFor(cfg.codespace, cfg.port, true);
      $("btn-open-panel").href = panelUrlFor(cfg.codespace, cfg.port);
    } else {
      const demo = `https://<your-codespace>-${cfg.port || 8080}.app.github.dev/?autoinstall=1&software=${encodeURIComponent(swCfg.software)}&version=${encodeURIComponent(ver)}&ram=${swCfg.ram}${swCfg.eula ? "&eula=1" : ""}${swCfg.autoStart ? "&autostart=1" : ""}`;
      previewEl.textContent = demo;
    }
  }

  function renderSoftwareGrid() {
    const grid = $("launcher-sw-grid");
    grid.innerHTML = "";
    const items = SOFTWARE_CATALOG.filter((s) => activeCategory === "all" || s.category === activeCategory);
    for (const s of items) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `sw-card${s.id === swCfg.software ? " selected" : ""}`;
      const head = document.createElement("div");
      head.className = "sw-card-head";
      const nm = document.createElement("span");
      nm.className = "sw-card-name";
      nm.textContent = s.name;
      const tag = document.createElement("span");
      tag.className = `sw-card-tag ${s.tagCls}`;
      tag.textContent = s.tag;
      head.append(nm, tag);
      const desc = document.createElement("div");
      desc.className = "sw-card-desc";
      desc.textContent = s.desc;
      btn.append(head, desc);
      btn.onclick = () => selectSoftware(s.id);
      grid.appendChild(btn);
    }
  }

  function sortVersionsDesc(list) {
    return Array.from(new Set(list)).sort((a, b) => {
      const pa = a.split(".").map((n) => parseInt(n, 10) || 0);
      const pb = b.split(".").map((n) => parseInt(n, 10) || 0);
      for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
        const d = (pb[i] || 0) - (pa[i] || 0);
        if (d !== 0) return d;
      }
      return 0;
    });
  }

  async function fetchLiveVersions(sw) {
    try {
      if (sw === "bungeecord") return ["latest"];
      if (sw === "paper" || sw === "folia" || sw === "velocity" || sw === "waterfall") {
        const res = await fetch(`https://fill.papermc.io/v3/projects/${sw}`);
        if (!res.ok) throw new Error("HTTP " + res.status);
        const data = await res.json();
        const raw = [];
        if (data.versions && typeof data.versions === "object") {
          for (const arr of Object.values(data.versions)) {
            if (Array.isArray(arr)) raw.push(...arr.map(String));
          }
        }
        const sorted = sortVersionsDesc(raw).slice(0, 35);
        return sorted.length ? sorted : FALLBACK_VERSIONS;
      }
      if (sw === "purpur") {
        const res = await fetch("https://api.purpurmc.org/v2/purpur");
        if (!res.ok) throw new Error("HTTP " + res.status);
        const data = await res.json();
        const sorted = sortVersionsDesc((data.versions || []).map(String)).slice(0, 35);
        return sorted.length ? sorted : FALLBACK_VERSIONS;
      }
      if (sw === "fabric") {
        const res = await fetch("https://meta.fabricmc.net/v2/versions/game");
        if (!res.ok) throw new Error("HTTP " + res.status);
        const data = await res.json();
        const sorted = sortVersionsDesc(data.filter((x) => x.stable).map((x) => String(x.version))).slice(0, 35);
        return sorted.length ? sorted : FALLBACK_VERSIONS;
      }
      if (sw === "quilt") {
        const res = await fetch("https://meta.quiltmc.org/v3/versions/game");
        if (!res.ok) throw new Error("HTTP " + res.status);
        const data = await res.json();
        const sorted = sortVersionsDesc(data.filter((x) => x.stable).map((x) => String(x.version))).slice(0, 35);
        return sorted.length ? sorted : FALLBACK_VERSIONS;
      }
      return FALLBACK_VERSIONS;
    } catch {
      return FALLBACK_VERSIONS;
    }
  }

  async function selectSoftware(id) {
    swCfg.software = id;
    renderSoftwareGrid();
    const sel = $("sw-version-select");
    sel.innerHTML = `<option value="">Loading…</option>`;
    const versions = await fetchLiveVersions(id);
    sel.innerHTML = "";
    for (const v of versions) {
      const opt = document.createElement("option");
      opt.value = v;
      opt.textContent = v;
      sel.appendChild(opt);
    }
    if (versions.includes(swCfg.version)) {
      sel.value = swCfg.version;
    } else {
      swCfg.version = versions[0] || "1.21.4";
      sel.value = swCfg.version;
    }
    saveSwCfg();
  }

  function ghHeaders(token) {
    return {
      Accept: "application/vnd.github+json",
      Authorization: `Bearer ${token}`,
      "X-GitHub-Api-Version": "2022-11-28",
    };
  }

  function readFormCfg() {
    const sel = $("select-codespace");
    const csName = (!sel.classList.contains("hidden") && sel.value)
      ? sel.value.trim()
      : $("input-codespace").value.trim();
    return {
      repo: $("input-repo").value.trim() || "IMpasta218/MCHOST",
      token: $("input-token").value.trim(),
      codespace: csName,
      port: parseInt($("input-port").value, 10) || 8080,
      autoOpen: $("chk-auto-open").checked,
    };
  }

  function applyCfgToUI(cfg) {
    const repo = cfg.repo || "IMpasta218/MCHOST";
    $("input-repo").value = repo;
    $("input-token").value = cfg.token || "";
    $("input-codespace").value = cfg.codespace || "";
    $("input-port").value = String(cfg.port || 8080);
    $("chk-auto-open").checked = cfg.autoOpen !== false;

    $("repo-link").href = `https://github.com/${repo}`;
    $("btn-open-github").href = cfg.codespace
      ? `https://github.com/codespaces/${encodeURIComponent(cfg.codespace)}`
      : `https://codespaces.new/${repo}`;

    const hasToken = Boolean(cfg.token);
    $("token-badge").textContent = hasToken ? "Token saved locally" : "No token saved";
    $("token-badge").className = `badge ${hasToken ? "badge-success" : "badge-neutral"}`;

    if (cfg.codespace) {
      $("btn-open-panel").href = panelUrlFor(cfg.codespace, cfg.port);
      $("btn-open-panel").classList.remove("hidden");
    } else {
      $("btn-open-panel").classList.add("hidden");
    }
    updatePlanPreview();
  }

  async function findCodespaces() {
    const cfg = readFormCfg();
    if (!cfg.token) {
      log("Enter a GitHub token with 'codespace' scope first.");
      return;
    }
    log("Fetching your GitHub Codespaces...");
    try {
      const res = await fetch("https://api.github.com/user/codespaces", { headers: ghHeaders(cfg.token) });
      const data = await res.json();
      if (!res.ok) throw new Error(data.message || `HTTP ${res.status}`);
      const list = data.codespaces || [];
      const matching = list.filter((c) => (c.repository?.full_name || "").toLowerCase() === cfg.repo.toLowerCase());
      const pool = matching.length ? matching : list;
      if (pool.length === 0) {
        log("No Codespaces found. Click 'Create / Open on GitHub' to create one first.");
        return;
      }
      const sel = $("select-codespace");
      sel.innerHTML = "";
      for (const cs of pool) {
        const opt = document.createElement("option");
        opt.value = cs.name;
        opt.textContent = `${cs.name} (${cs.state})`;
        sel.appendChild(opt);
      }
      sel.classList.remove("hidden");
      $("input-codespace").classList.add("hidden");
      if (cfg.codespace && pool.some((c) => c.name === cfg.codespace)) {
        sel.value = cfg.codespace;
      }
      const picked = pool.find((c) => c.name === sel.value) || pool[0];
      saveCfg({ ...cfg, codespace: picked.name });
      applyCfgToUI({ ...cfg, codespace: picked.name });
      updateFromState(picked.state, picked.name, cfg.port);
      log(`Found ${pool.length} Codespace(s). Selected '${picked.name}' (${picked.state}).`);
    } catch (err) {
      setStatus("error", "API Error");
      log(`Could not list Codespaces: ${err.message}`);
    }
  }

  function updateFromState(csState, name, port) {
    const s = String(csState || "").toLowerCase();
    if (s === "available") {
      setStatus("online", "Codespace Online");
      $("btn-open-panel").href = panelUrlFor(name, port);
      $("btn-open-panel").classList.remove("hidden");
      $("btn-start-label").textContent = swCfg.includeInstall && swCfg.eula ? "Open & Auto-Install" : "Open & Start Minecraft";
      $("btn-start-all").disabled = false;
    } else if (s === "starting" || s === "rebuilding" || s === "queued") {
      setStatus("starting", csState);
      $("btn-start-label").textContent = `Starting (${csState})…`;
      $("btn-start-all").disabled = true;
    } else if (s === "shutdown" || s === "stopped") {
      setStatus("idle", "Codespace Stopped");
      $("btn-start-label").textContent = "Start Codespace & Server";
      $("btn-start-all").disabled = false;
    } else {
      setStatus("idle", csState || "Ready");
      $("btn-start-all").disabled = false;
    }
  }

  async function refreshStatus() {
    const cfg = loadCfg();
    if (!cfg.token || !cfg.codespace) return null;
    const res = await fetch(`https://api.github.com/user/codespaces/${encodeURIComponent(cfg.codespace)}`, {
      headers: ghHeaders(cfg.token),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.message || `HTTP ${res.status}`);
    updateFromState(data.state, cfg.codespace, cfg.port || 8080);
    return data;
  }

  async function startCodespaceAndServer(forceAutoInstall = false) {
    if (forceAutoInstall && !swCfg.eula) {
      log("Please check 'I accept the Minecraft EULA' first to auto-install.");
      $("chk-sw-eula").focus();
      return;
    }
    const cfg = readFormCfg();
    saveCfg(cfg);
    applyCfgToUI(cfg);
    const includeInstall = forceAutoInstall ? true : (swCfg.includeInstall && swCfg.eula);
    const targetUrl = cfg.codespace ? panelUrlFor(cfg.codespace, cfg.port, includeInstall) : "";

    // Zero-token fallback: open GitHub Codespaces directly
    if (!cfg.token || !cfg.codespace) {
      const target = cfg.codespace
        ? targetUrl
        : `https://codespaces.new/${cfg.repo}`;
      log(cfg.codespace
        ? `Opening MCHOST panel with your preset: ${target}`
        : "No Codespace connected yet — opening GitHub to create one.");
      window.open(target, "_blank", "noopener,noreferrer");
      return;
    }

    stopPolling();
    startElapsed();
    $("launcher-log").textContent = "";
    setStatus("starting", "Sending Start Signal");
    $("btn-start-all").disabled = true;
    $("btn-start-label").textContent = "Starting Codespace…";

    try {
      const current = await refreshStatus();
      if (current && String(current.state).toLowerCase() === "available") {
        stopElapsed();
        log(`Codespace '${cfg.codespace}' is already online!`);
        if (includeInstall) {
          log(`Opening panel to auto-install ${swCfg.software.toUpperCase()} ${chosenVersion()} (${swCfg.ram} MB)…`);
        }
        log(`URL: ${targetUrl}`);
        window.open(targetUrl, "_blank", "noopener,noreferrer");
        return;
      }

      log(`Calling GitHub API to start '${cfg.codespace}'…`);
      const res = await fetch(`https://api.github.com/user/codespaces/${encodeURIComponent(cfg.codespace)}/start`, {
        method: "POST",
        headers: ghHeaders(cfg.token),
      });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.message || `HTTP ${res.status}`);
      }
      log("Start request accepted. Waiting for Codespace container to boot…");

      let attempts = 0;
      pollTimer = setInterval(async () => {
        attempts += 1;
        try {
          const info = await refreshStatus();
          if (info && String(info.state).toLowerCase() === "available") {
            stopPolling();
            stopElapsed();
            log(`Codespace is online! Waiting 4s for MCHOST panel on port ${cfg.port}…`);
            setTimeout(() => {
              log(`Ready: ${targetUrl}`);
              $("btn-open-panel").href = targetUrl;
              $("btn-open-panel").classList.remove("hidden");
              if (cfg.autoOpen) {
                window.open(targetUrl, "_blank", "noopener,noreferrer");
              }
            }, 4000);
          } else if (attempts >= 45) {
            stopPolling();
            stopElapsed();
            setStatus("error", "Timed out");
            $("btn-start-all").disabled = false;
            $("btn-start-label").textContent = "Retry Start";
            log("Timed out waiting for Codespace to become Available. Check GitHub Codespaces directly.");
          }
        } catch (pollErr) {
          log(`Status check warning: ${pollErr.message}`);
        }
      }, 4000);
    } catch (err) {
      stopElapsed();
      stopPolling();
      setStatus("error", "Start Failed");
      $("btn-start-all").disabled = false;
      $("btn-start-label").textContent = "Start Codespace & Server";
      log(`Failed to start Codespace: ${err.message}`);
    }
  }

  // ===== Initialize UI =====
  $("sw-version-custom").value = swCfg.customVersion;
  $("sw-loader-input").value = swCfg.loaderVersion;
  $("sw-ram-range").value = String(swCfg.ram);
  $("chk-include-install").checked = swCfg.includeInstall;
  $("chk-sw-autostart").checked = swCfg.autoStart;
  $("chk-sw-wipe").checked = swCfg.wipe;
  $("chk-sw-eula").checked = swCfg.eula;

  renderSoftwareGrid();
  selectSoftware(swCfg.software);

  const initial = loadCfg();
  applyCfgToUI(initial);
  if (initial.token && initial.codespace) {
    refreshStatus().catch(() => {});
  }

  async function searchLauncherModpacks() {
    const box = $("lmp-results");
    box.innerHTML = `<div class="muted small">Searching Modrinth modpacks…</div>`;
    try {
      const facets = [["project_type:modpack"]];
      const loader = $("lmp-loader").value;
      const mcver = $("lmp-mcver").value.trim();
      if (loader) facets.push([`categories:${loader}`]);
      if (mcver) facets.push([`versions:${mcver}`]);
      const qs = new URLSearchParams({
        query: $("lmp-query").value.trim(),
        facets: JSON.stringify(facets),
        index: "downloads",
        limit: "12",
      });
      const res = await fetch(`https://api.modrinth.com/v2/search?${qs.toString()}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      mpSearched = true;
      box.innerHTML = "";
      const hits = data.hits || [];
      if (!hits.length) {
        box.innerHTML = `<div class="muted small">No modpacks matched your search.</div>`;
        return;
      }
      for (const h of hits) {
        const card = document.createElement("div");
        card.className = `lmp-card${selectedModpack.id === h.project_id ? " selected" : ""}`;
        const head = document.createElement("div");
        head.className = "lmp-head";
        if (h.icon_url) {
          const img = document.createElement("img");
          img.className = "lmp-icon";
          img.src = h.icon_url;
          img.alt = "";
          img.loading = "lazy";
          head.appendChild(img);
        }
        const meta = document.createElement("div");
        const title = document.createElement("div");
        title.className = "lmp-title";
        title.textContent = h.title;
        const sub = document.createElement("div");
        sub.className = "lmp-sub";
        sub.textContent = `by ${h.author || "Unknown"}`;
        meta.append(title, sub);
        head.appendChild(meta);

        const desc = document.createElement("div");
        desc.className = "lmp-desc";
        desc.textContent = h.description || "";

        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "btn btn-primary";
        btn.style.padding = "6px 10px";
        btn.style.fontSize = "12px";
        btn.textContent = selectedModpack.id === h.project_id ? "Selected ✓" : "Select Modpack";
        btn.onclick = () => pickLauncherModpack(h);

        card.append(head, desc, btn);
        box.appendChild(card);
      }
    } catch (err) {
      box.innerHTML = `<div class="muted small">Could not load Modrinth modpacks: ${err.message}</div>`;
    }
  }

  async function pickLauncherModpack(hit) {
    $("lmp-selected-bar").classList.remove("hidden");
    $("lmp-selected-title").textContent = hit.title;
    const sel = $("lmp-version-select");
    sel.innerHTML = `<option value="">Loading versions…</option>`;
    try {
      const res = await fetch(`https://api.modrinth.com/v2/project/${encodeURIComponent(hit.project_id)}/version`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const versions = await res.json();
      sel.innerHTML = "";
      for (const v of versions.slice(0, 25)) {
        const opt = document.createElement("option");
        opt.value = v.id;
        const gv = (v.game_versions || []).slice(0, 2).join(",");
        const ld = (v.loaders || []).join(",");
        opt.textContent = `${v.version_number || v.name} (${ld}${gv ? ` · ${gv}` : ""})`;
        sel.appendChild(opt);
      }
      selectedModpack = {
        id: hit.project_id,
        title: hit.title,
        versionId: sel.value || "",
        versionLabel: sel.options[sel.selectedIndex]?.textContent || "",
      };
      updatePlanPreview();
      searchLauncherModpacks();
    } catch (err) {
      sel.innerHTML = `<option value="">Failed to load versions</option>`;
      log(`Modpack version lookup failed: ${err.message}`);
    }
  }

  // Wire Software vs Modpacks mode switch
  document.querySelectorAll(".mode-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      pickerMode = btn.dataset.mode;
      document.querySelectorAll(".mode-btn").forEach((b) => b.classList.toggle("active", b.dataset.mode === pickerMode));
      $("mode-software-panel").classList.toggle("hidden", pickerMode !== "software");
      $("mode-modpack-panel").classList.toggle("hidden", pickerMode !== "modpack");
      if (pickerMode === "modpack" && !mpSearched) searchLauncherModpacks();
      updatePlanPreview();
    });
  });

  $("launcher-mp-form").addEventListener("submit", (e) => {
    e.preventDefault();
    searchLauncherModpacks();
  });
  $("lmp-version-select").addEventListener("change", (e) => {
    selectedModpack.versionId = e.target.value;
    selectedModpack.versionLabel = e.target.options[e.target.selectedIndex]?.textContent || "";
    updatePlanPreview();
  });

  // Wire Software Picker events
  document.querySelectorAll("#sw-cat-pills .pill-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeCategory = btn.dataset.cat;
      document.querySelectorAll("#sw-cat-pills .pill-btn").forEach((b) => b.classList.toggle("active", b.dataset.cat === activeCategory));
      renderSoftwareGrid();
    });
  });
  $("sw-version-select").addEventListener("change", (e) => { swCfg.version = e.target.value; saveSwCfg(); });
  $("sw-version-custom").addEventListener("input", (e) => { swCfg.customVersion = e.target.value; saveSwCfg(); });
  $("sw-loader-input").addEventListener("input", (e) => { swCfg.loaderVersion = e.target.value; saveSwCfg(); });
  $("sw-ram-range").addEventListener("input", (e) => { swCfg.ram = parseInt(e.target.value, 10) || 4096; saveSwCfg(); });
  $("chk-include-install").addEventListener("change", (e) => { swCfg.includeInstall = e.target.checked; saveSwCfg(); });
  $("chk-sw-autostart").addEventListener("change", (e) => { swCfg.autoStart = e.target.checked; saveSwCfg(); });
  $("chk-sw-wipe").addEventListener("change", (e) => { swCfg.wipe = e.target.checked; saveSwCfg(); });
  $("chk-sw-eula").addEventListener("change", (e) => { swCfg.eula = e.target.checked; saveSwCfg(); });

  $("btn-copy-install-link").addEventListener("click", async () => {
    const cfg = readFormCfg();
    if (!cfg.codespace) {
      log("Enter or detect your Codespace name first to build a copyable auto-install link.");
      return;
    }
    const url = panelUrlFor(cfg.codespace, cfg.port, true);
    try {
      await navigator.clipboard.writeText(url);
      log(`Copied auto-install link: ${url}`);
    } catch {
      log(`Auto-install link: ${url}`);
    }
  });
  $("btn-install-now").addEventListener("click", () => startCodespaceAndServer(true));

  // Wire Launcher events
  $("btn-start-all").addEventListener("click", () => startCodespaceAndServer(false));
  $("btn-detect").addEventListener("click", findCodespaces);
  $("btn-save-cfg").addEventListener("click", () => {
    const cfg = readFormCfg();
    saveCfg(cfg);
    applyCfgToUI(cfg);
    log("Saved configuration in this browser's localStorage.");
    if (cfg.token && cfg.codespace) {
      refreshStatus().catch((err) => log(`Status check failed: ${err.message}`));
    }
  });
  $("btn-clear-cfg").addEventListener("click", () => {
    localStorage.removeItem(STORAGE_KEY);
    $("select-codespace").classList.add("hidden");
    $("input-codespace").classList.remove("hidden");
    applyCfgToUI({ repo: "IMpasta218/MCHOST", port: 8080, autoOpen: true });
    setStatus("idle", "Ready to launch");
    log("Cleared saved GitHub token and settings from this browser.");
  });
  $("select-codespace").addEventListener("change", () => {
    const cfg = readFormCfg();
    saveCfg(cfg);
    applyCfgToUI(cfg);
  });
  $("input-codespace").addEventListener("input", updatePlanPreview);
  $("input-port").addEventListener("input", updatePlanPreview);
})();
