(() => {
  "use strict";

  const STORAGE_KEY = "mchost_launcher_cfg_v1";
  const $ = (id) => document.getElementById(id);

  let pollTimer = null;
  let elapsedTimer = null;
  let startedAt = 0;

  function loadCfg() {
    try {
      return JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}");
    } catch {
      return {};
    }
  }

  function saveCfg(cfg) {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(cfg));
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
    if (elapsedTimer) {
      clearInterval(elapsedTimer);
      elapsedTimer = null;
    }
  }

  function stopPolling() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function panelUrlFor(name, port, autostart = true) {
    const base = `https://${name}-${port || 8080}.app.github.dev`;
    return autostart ? `${base}/?autostart=1` : base;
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
      $("btn-open-panel").href = panelUrlFor(cfg.codespace, cfg.port, true);
      $("btn-open-panel").classList.remove("hidden");
    } else {
      $("btn-open-panel").classList.add("hidden");
    }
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
      $("btn-open-panel").href = panelUrlFor(name, port, true);
      $("btn-open-panel").classList.remove("hidden");
      $("btn-start-label").textContent = "Open & Start Minecraft";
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

  async function startCodespaceAndServer() {
    const cfg = readFormCfg();
    saveCfg(cfg);
    applyCfgToUI(cfg);

    // Zero-token fallback: open GitHub Codespaces directly
    if (!cfg.token || !cfg.codespace) {
      const target = cfg.codespace
        ? `https://github.com/codespaces/${encodeURIComponent(cfg.codespace)}`
        : `https://codespaces.new/${cfg.repo}`;
      log("No API token saved — opening GitHub Codespaces directly in a new tab.");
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
      const targetUrl = panelUrlFor(cfg.codespace, cfg.port, true);
      if (current && String(current.state).toLowerCase() === "available") {
        stopElapsed();
        log(`Codespace '${cfg.codespace}' is already online!`);
        log(`Opening panel: ${targetUrl}`);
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
            log("Codespace is online! Waiting 4s for MCHOST panel on port " + cfg.port + "…");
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

  // Wire UI
  const initial = loadCfg();
  applyCfgToUI(initial);
  if (initial.token && initial.codespace) {
    refreshStatus().catch(() => {});
  }

  $("btn-start-all").addEventListener("click", startCodespaceAndServer);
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
})();
