(() => {
  "use strict";

  // ===== Application State =====
  const state = {
    config: {},
    server: { state: "offline", jarInstalled: false, uptimeSeconds: 0, players: [], playerCount: 0 },
    stats: null,
    tunnel: { installed: false, status: "stopped", claimUrl: "", publicAddress: "", logs: [] },
    java: {},
    codespace: {},
    logs: [],
    showTimestamps: false,
    autoScroll: true,
    filterText: "",
    cmdHistory: [],
    cmdHistIdx: -1,
    cpuHistory: new Array(30).fill(0),
    memHistory: new Array(30).fill(0),
    currentPath: "",
    editingPath: "",
    propsRawMode: false,
    propsData: {},
    propsRawText: "",
    sse: null,
    activeTab: "console",
    installOpenManual: false,
  };

  const $ = (id) => document.getElementById(id);

  // ===== Helpers =====
  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatBytes(bytes) {
    if (!bytes || bytes <= 0) return "0 B";
    const units = ["B", "KiB", "MiB", "GiB", "TiB"];
    let i = 0;
    let n = bytes;
    while (n >= 1024 && i < units.length - 1) {
      n /= 1024;
      i += 1;
    }
    return `${n.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
  }

  function formatUptime(sec) {
    if (!sec || sec <= 0) return "0s";
    const d = Math.floor(sec / 86400);
    const h = Math.floor((sec % 86400) / 3600);
    const m = Math.floor((sec % 3600) / 60);
    const s = sec % 60;
    if (d > 0) return `${d}d ${h}h ${m}m`;
    if (h > 0) return `${h}h ${m}m ${s}s`;
    if (m > 0) return `${m}m ${s}s`;
    return `${s}s`;
  }

  function formatDate(ms) {
    if (!ms) return "—";
    try {
      return new Date(ms).toLocaleString();
    } catch {
      return "—";
    }
  }

  function toast(message, kind = "info") {
    const container = $("toast-container");
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = message;
    container.appendChild(el);
    setTimeout(() => {
      el.remove();
    }, 3800);
  }

  async function copyText(text, label = "Copied to clipboard") {
    try {
      await navigator.clipboard.writeText(text);
      toast(label, "success");
    } catch {
      toast("Could not copy automatically", "warn");
    }
  }

  async function api(path, opts = {}) {
    const res = await fetch(path, {
      credentials: "same-origin",
      headers: opts.body && !(opts.body instanceof ArrayBuffer) && typeof opts.body === "object"
        ? { "Content-Type": "application/json", ...(opts.headers || {}) }
        : (opts.headers || {}),
      method: opts.method || "GET",
      body: opts.body && typeof opts.body === "object" && !(opts.body instanceof File) && !(opts.body instanceof Blob)
        ? JSON.stringify(opts.body)
        : opts.body,
    });
    if (res.status === 401 && path !== "/api/auth/login") {
      showLogin();
      throw new Error("Authentication required");
    }
    const text = await res.text();
    let data = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      data = { error: text || res.statusText };
    }
    if (!res.ok) {
      throw new Error(data.error || `Request failed (${res.status})`);
    }
    return data;
  }

  // ===== Custom Dialog Modal =====
  function openDialog({ title, bodyEl, okLabel = "Confirm", okClass = "btn-primary", onConfirm }) {
    $("dialog-title").textContent = title;
    const body = $("dialog-body");
    body.innerHTML = "";
    body.appendChild(bodyEl);
    const okBtn = $("dialog-ok-btn");
    okBtn.textContent = okLabel;
    okBtn.className = `btn ${okClass}`;
    $("dialog-modal").classList.remove("hidden");

    const close = () => {
      $("dialog-modal").classList.add("hidden");
      okBtn.onclick = null;
      $("dialog-cancel-btn").onclick = null;
      $("dialog-close-btn").onclick = null;
    };

    $("dialog-cancel-btn").onclick = close;
    $("dialog-close-btn").onclick = close;
    okBtn.onclick = async () => {
      try {
        const keepOpen = await onConfirm();
        if (!keepOpen) close();
      } catch (err) {
        toast(err.message || "Action failed", "error");
      }
    };
  }

  function promptModal({ title, label, initial = "", placeholder = "", okLabel = "Save", onSubmit }) {
    const wrap = document.createElement("div");
    const lbl = document.createElement("label");
    lbl.className = "field-label";
    lbl.textContent = label;
    const input = document.createElement("input");
    input.className = "input";
    input.type = "text";
    input.value = initial;
    input.placeholder = placeholder;
    wrap.append(lbl, input);
    openDialog({
      title,
      bodyEl: wrap,
      okLabel,
      onConfirm: async () => {
        const val = input.value.trim();
        if (!val) {
          toast("Please enter a value", "warn");
          return true;
        }
        await onSubmit(val);
        return false;
      },
    });
    setTimeout(() => input.focus(), 40);
  }

  function confirmModal({ title, message, okLabel = "Confirm", okClass = "btn-danger", requireText = "", onConfirm }) {
    const wrap = document.createElement("div");
    const p = document.createElement("p");
    p.style.margin = "0";
    p.textContent = message;
    wrap.appendChild(p);
    let input = null;
    if (requireText) {
      const lbl = document.createElement("label");
      lbl.className = "field-label";
      lbl.style.marginTop = "12px";
      lbl.textContent = `Type ${requireText} to confirm`;
      input = document.createElement("input");
      input.className = "input mono";
      input.placeholder = requireText;
      wrap.append(lbl, input);
    }
    openDialog({
      title,
      bodyEl: wrap,
      okLabel,
      okClass,
      onConfirm: async () => {
        if (requireText && input.value.trim() !== requireText) {
          toast(`Please type ${requireText} exactly`, "warn");
          return true;
        }
        await onConfirm(input ? input.value.trim() : "");
        return false;
      },
    });
    if (input) setTimeout(() => input.focus(), 40);
  }

  // ===== ANSI Safe Log Line Builder =====
  const ANSI_COLORS = {
    30: "#64748b", 31: "#f87171", 32: "#34d399", 33: "#fbbf24",
    34: "#60a5fa", 35: "#c084fc", 36: "#22d3ee", 37: "#e2e8f0",
    90: "#94a3b8", 91: "#fca5a5", 92: "#6ee7b7", 93: "#fde68a",
    94: "#93c5fd", 95: "#d8b4fe", 96: "#67e8f9", 97: "#f8fafc",
  };

  function createLogElement(entry) {
    const row = document.createElement("div");
    const raw = entry.line || "";
    let cls = `log-line source-${entry.source || "server"}`;
    if (entry.source === "server") {
      if (/\b(ERROR|FATAL|SEVERE|Exception)\b/i.test(raw)) cls += " level-error";
      else if (/\bWARN(?:ING)?\b/i.test(raw)) cls += " level-warn";
    }
    row.className = cls;

    if (state.showTimestamps && entry.ts) {
      const ts = document.createElement("span");
      ts.className = "log-ts";
      ts.textContent = `[${new Date(entry.ts).toLocaleTimeString()}]`;
      row.appendChild(ts);
    }

    // Parse simple ANSI SGR color sequences without innerHTML
    const parts = raw.split(/\x1b\[([0-9;]*)m/);
    let currentColor = "";
    let bold = false;
    for (let i = 0; i < parts.length; i++) {
      if (i % 2 === 0) {
        if (!parts[i]) continue;
        if (currentColor || bold) {
          const span = document.createElement("span");
          if (currentColor) span.style.color = currentColor;
          if (bold) span.style.fontWeight = "600";
          span.textContent = parts[i];
          row.appendChild(span);
        } else {
          row.appendChild(document.createTextNode(parts[i]));
        }
      } else {
        const codes = (parts[i] || "0").split(";").map((n) => parseInt(n, 10));
        for (const c of codes) {
          if (c === 0) { currentColor = ""; bold = false; }
          else if (c === 1) { bold = true; }
          else if (c === 22) { bold = false; }
          else if (c === 39) { currentColor = ""; }
          else if (ANSI_COLORS[c]) { currentColor = ANSI_COLORS[c]; }
        }
      }
    }
    return row;
  }

  function renderAllLogs() {
    const out = $("console-output");
    out.innerHTML = "";
    const filter = state.filterText.toLowerCase();
    const frag = document.createDocumentFragment();
    for (const entry of state.logs) {
      if (filter && !(entry.line || "").toLowerCase().includes(filter)) continue;
      frag.appendChild(createLogElement(entry));
    }
    out.appendChild(frag);
    if (state.autoScroll) out.scrollTop = out.scrollHeight;
  }

  function appendLog(entry) {
    state.logs.push(entry);
    if (state.logs.length > 1000) state.logs.shift();
    const filter = state.filterText.toLowerCase();
    if (filter && !(entry.line || "").toLowerCase().includes(filter)) return;
    const out = $("console-output");
    out.appendChild(createLogElement(entry));
    while (out.childNodes.length > 1000) out.removeChild(out.firstChild);
    if (state.autoScroll) out.scrollTop = out.scrollHeight;
  }

  // ===== Live SVG Sparklines =====
  function renderSparkline(svgId, values, maxVal, strokeColor, fillColor) {
    const svg = $(svgId);
    if (!svg) return;
    const w = 300;
    const h = 72;
    const pad = 4;
    const cap = Math.max(1, maxVal);
    const step = w / Math.max(1, values.length - 1);
    const pts = values.map((v, i) => {
      const clamped = Math.max(0, Math.min(cap, v));
      const x = (i * step).toFixed(1);
      const y = (h - pad - (clamped / cap) * (h - pad * 2)).toFixed(1);
      return `${x},${y}`;
    });
    const area = `0,${h} ${pts.join(" ")} ${w},${h}`;
    const line = pts.join(" ");
    svg.innerHTML = `
      <line x1="0" y1="${h * 0.25}" x2="${w}" y2="${h * 0.25}" stroke="#263449" stroke-width="1" stroke-dasharray="3 4"/>
      <line x1="0" y1="${h * 0.5}" x2="${w}" y2="${h * 0.5}" stroke="#263449" stroke-width="1" stroke-dasharray="3 4"/>
      <line x1="0" y1="${h * 0.75}" x2="${w}" y2="${h * 0.75}" stroke="#263449" stroke-width="1" stroke-dasharray="3 4"/>
      <polygon points="${area}" fill="${fillColor}" />
      <polyline points="${line}" fill="none" stroke="${strokeColor}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>
    `;
  }

  // ===== UI Renderers =====
  function renderStatus() {
    const s = state.server;
    const st = s.state || "offline";
    const labels = {
      offline: "Offline",
      installing: "Installing",
      starting: "Starting",
      online: "Online",
      stopping: "Stopping",
      crashed: "Crashed",
    };

    const pill = $("nav-status-pill");
    pill.className = `status-pill ${st}`;
    pill.querySelector(".status-text").textContent = labels[st] || st;

    const busy = st === "installing";
    const running = st === "online" || st === "starting";
    const stopping = st === "stopping";
    $("btn-start").disabled = busy || running || stopping || !s.jarInstalled;
    $("btn-restart").disabled = busy || stopping || !s.jarInstalled;
    $("btn-stop").disabled = !running;
    $("btn-kill").disabled = st === "offline" || st === "crashed" || busy;

    $("stat-uptime").textContent = running || stopping ? formatUptime(s.uptimeSeconds) : labels[st] || "Offline";
    $("stat-players").textContent = `${s.playerCount || 0} online`;
    const sw = (state.config.software || "paper").toUpperCase();
    const ver = s.detectedVersion || state.config.version || "";
    $("stat-software").textContent = s.jarInstalled ? `${sw} ${ver}`.trim() : `${sw} — not installed`;

    // Show quick setup banner when no jar installed (or user explicitly opened it)
    const showSetup = !s.jarInstalled || state.installOpenManual;
    $("setup-banner").classList.toggle("hidden", !showSetup);
    $("btn-install-server").disabled = busy || running || stopping;
    $("btn-install-server").textContent = busy ? "Installing…" : "Install Server";

    // Player chips in Settings
    const chips = $("online-players-chips");
    chips.innerHTML = "";
    if ((s.players || []).length > 0) {
      for (const p of s.players) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "player-chip";
        b.textContent = p;
        b.onclick = () => { $("player-name-input").value = p; };
        chips.appendChild(b);
      }
    } else {
      const span = document.createElement("span");
      span.className = "muted small";
      span.textContent = "No players online right now.";
      chips.appendChild(span);
    }
  }

  function renderStats(snap) {
    if (!snap) return;
    state.stats = snap;
    const cpu = Number(snap.cpuPercent || 0);
    const memUsed = snap.memory ? snap.memory.usedMb : 0;
    const memTotal = snap.memory ? snap.memory.totalMb : 0;
    const diskDir = snap.serverDirBytes || 0;
    const diskFree = snap.disk ? snap.disk.freeBytes : 0;

    $("stat-cpu").textContent = `${cpu.toFixed(1)}%`;
    $("stat-cpu-sub").textContent = `${snap.cpuCores || 1} vCPU cores`;
    $("chart-cpu-val").textContent = `${cpu.toFixed(1)}%`;

    $("stat-memory").textContent = `${memUsed} MiB`;
    $("stat-memory-sub").textContent = `of ${memTotal} MiB host RAM`;
    $("chart-mem-val").textContent = `${memUsed} / ${memTotal} MiB`;

    $("stat-disk").textContent = formatBytes(diskDir);
    $("stat-disk-sub").textContent = `${formatBytes(diskFree)} free on disk`;

    state.cpuHistory.push(cpu);
    if (state.cpuHistory.length > 30) state.cpuHistory.shift();
    state.memHistory.push(memUsed);
    if (state.memHistory.length > 30) state.memHistory.shift();

    renderSparkline("chart-cpu", state.cpuHistory, 100, "#38bdf8", "rgba(14, 165, 233, 0.16)");
    renderSparkline("chart-mem", state.memHistory, memTotal || 100, "#34d399", "rgba(16, 185, 129, 0.16)");

    // Adjust setup RAM slider max safely based on host RAM
    const slider = $("setup-memory");
    if (memTotal >= 1536) {
      const safeMax = Math.max(1024, Math.floor((memTotal - 1024) / 512) * 512);
      slider.max = String(safeMax);
      if (parseInt(slider.value, 10) > safeMax) {
        slider.value = String(safeMax);
        $("setup-memory-label").textContent = `${safeMax} MB`;
      }
    }

    if (snap.server) {
      state.server = snap.server;
      renderStatus();
    }
  }

  function renderTunnel() {
    const t = state.tunnel;
    const badge = $("tunnel-badge");
    const statusMap = {
      stopped: ["Stopped", "badge-neutral"],
      installing: ["Installing", "badge-info"],
      starting: ["Starting", "badge-warn"],
      running: ["Running", "badge-success"],
      error: ["Error", "badge-warn"],
    };
    const [label, bcls] = statusMap[t.status] || ["Stopped", "badge-neutral"];
    badge.textContent = label;
    badge.className = `badge ${bcls}`;

    $("btn-tunnel-install").disabled = t.installed || t.status === "installing";
    $("btn-tunnel-install").textContent = t.installed ? "playit.gg Installed" : (t.status === "installing" ? "Installing…" : "Install playit.gg");
    $("btn-tunnel-start").disabled = !t.installed || t.status === "running" || t.status === "starting";
    $("btn-tunnel-stop").disabled = t.status !== "running" && t.status !== "starting";

    if (t.claimUrl) {
      $("tunnel-claim-box").classList.remove("hidden");
      const link = $("tunnel-claim-link");
      link.href = t.claimUrl;
      link.textContent = t.claimUrl;
    } else {
      $("tunnel-claim-box").classList.add("hidden");
    }

    if (t.publicAddress) {
      $("tunnel-addr-box").classList.remove("hidden");
      $("tunnel-public-addr").textContent = t.publicAddress;
      $("nav-tunnel-chip").classList.remove("hidden");
      $("nav-tunnel-addr").textContent = t.publicAddress;
      $("stat-address").textContent = t.publicAddress;
      $("stat-address-hint").textContent = "Public playit.gg address (click to copy)";
    } else {
      $("tunnel-addr-box").classList.add("hidden");
      $("nav-tunnel-chip").classList.add("hidden");
      $("stat-address").textContent = `127.0.0.1:${state.config.port || 25565}`;
      $("stat-address-hint").textContent = "Set up Network tunnel to share";
    }

    const logEl = $("tunnel-logs");
    logEl.textContent = (t.logs && t.logs.length > 0) ? t.logs.join("\n") : "playit.gg agent is not running.";
    logEl.scrollTop = logEl.scrollHeight;
  }

  function renderConfig() {
    const c = state.config;
    const name = c.serverName || "mc-codespace-01";
    $("nav-server-name").textContent = name;
    $("server-heading").textContent = name;
    $("server-description").textContent = c.description || "";
    $("net-port").textContent = c.port || 25565;

    $("st-name").value = name;
    $("st-desc").value = c.description || "";
    $("st-jar").value = c.jarFile || "server.jar";
    $("st-port").value = c.port || 25565;
    $("st-maxmem").value = c.memoryMb || 2048;
    $("st-minmem").value = c.minMemoryMb || 1024;
    $("st-flags").value = c.customJvmFlags || "";
    $("st-aikar").checked = Boolean(c.useAikarFlags);
    $("st-autorestart").checked = Boolean(c.autoRestart);
    $("st-eula").checked = Boolean(c.eulaAccepted);

    if (c.memoryMb) {
      $("setup-memory").value = String(c.memoryMb);
      $("setup-memory-label").textContent = `${c.memoryMb} MB`;
    }

    const authOn = Boolean(c.authEnabled);
    $("auth-status-badge").textContent = authOn ? "Enabled" : "Disabled";
    $("auth-status-badge").className = `badge ${authOn ? "badge-success" : "badge-warn"}`;
    $("current-pw-wrap").classList.toggle("hidden", !authOn);
    $("nav-logout-btn").classList.toggle("hidden", !authOn);

    if (state.codespace && state.codespace.isCodespace) {
      $("nav-env-badge").classList.remove("hidden");
    }
    if (state.java && state.java.version) {
      $("java-version-badge").textContent = state.java.available ? `Java ${state.java.major || "?"}` : "Java missing";
    }
  }

  // ===== Tab Switching =====
  function switchTab(tab) {
    state.activeTab = tab;
    document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tab}`));
    if (tab === "files") loadFiles(state.currentPath);
    if (tab === "schedules") loadSchedules();
    if (tab === "backups") loadBackups();
    if (tab === "settings") loadProperties();
    if (tab === "network") refreshTunnel();
  }

  // ===== Setup / Versions =====
  async function loadVersions(software) {
    const sel = $("setup-version");
    sel.innerHTML = `<option value="">Loading versions…</option>`;
    try {
      const data = await api(`/api/setup/versions?software=${encodeURIComponent(software)}`);
      sel.innerHTML = "";
      for (const v of data.versions || []) {
        const opt = document.createElement("option");
        opt.value = v;
        opt.textContent = v;
        sel.appendChild(opt);
      }
      if (!data.live) {
        toast("Using fallback version list (offline or API unavailable)", "warn");
      }
    } catch (err) {
      sel.innerHTML = `<option value="1.21.4">1.21.4</option>`;
      toast(err.message, "error");
    }
  }

  // ===== Files Tab =====
  function renderBreadcrumbs(path) {
    const bc = $("file-breadcrumbs");
    bc.innerHTML = "";
    const root = document.createElement("span");
    root.className = "crumb";
    root.textContent = "/server-data";
    root.onclick = () => loadFiles("");
    bc.appendChild(root);

    if (!path) return;
    const parts = path.split("/").filter(Boolean);
    let acc = "";
    for (const part of parts) {
      acc = acc ? `${acc}/${part}` : part;
      const target = acc;
      const sep = document.createElement("span");
      sep.className = "crumb-sep";
      sep.textContent = "/";
      const crumb = document.createElement("span");
      crumb.className = "crumb";
      crumb.textContent = part;
      crumb.onclick = () => loadFiles(target);
      bc.append(sep, crumb);
    }
  }

  function fileIconSvg(item) {
    if (item.isDir) {
      return `<svg class="file-icon dir" viewBox="0 0 24 24" fill="currentColor"><path d="M10 4H4a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-8l-2-2z"/></svg>`;
    }
    const isJar = item.name.endsWith(".jar");
    return `<svg class="file-icon ${isJar ? "jar" : ""}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>`;
  }

  async function loadFiles(path = "") {
    try {
      const data = await api(`/api/files?path=${encodeURIComponent(path)}`);
      state.currentPath = data.path || "";
      renderBreadcrumbs(state.currentPath);
      const tbody = $("file-tbody");
      tbody.innerHTML = "";

      if (state.currentPath) {
        const parent = state.currentPath.split("/").slice(0, -1).join("/");
        const tr = document.createElement("tr");
        const td = document.createElement("td");
        td.colSpan = 4;
        const cell = document.createElement("span");
        cell.className = "file-name-cell mono";
        cell.textContent = "..";
        cell.onclick = () => loadFiles(parent);
        td.appendChild(cell);
        tr.appendChild(td);
        tbody.appendChild(tr);
      }

      if ((data.items || []).length === 0) {
        const tr = document.createElement("tr");
        const td = document.createElement("td");
        td.colSpan = 4;
        td.className = "muted";
        td.style.textAlign = "center";
        td.style.padding = "28px";
        td.textContent = "This directory is empty.";
        tr.appendChild(td);
        tbody.appendChild(tr);
        return;
      }

      for (const item of data.items) {
        const tr = document.createElement("tr");

        const tdName = document.createElement("td");
        const cell = document.createElement("span");
        cell.className = "file-name-cell";
        cell.innerHTML = fileIconSvg(item);
        const nameText = document.createElement("span");
        nameText.textContent = item.name;
        cell.appendChild(nameText);
        cell.onclick = () => item.isDir ? loadFiles(item.path) : openEditor(item.path);
        tdName.appendChild(cell);

        const tdSize = document.createElement("td");
        tdSize.className = "mono muted col-size";
        tdSize.textContent = item.isDir ? "—" : formatBytes(item.size);

        const tdDate = document.createElement("td");
        tdDate.className = "muted col-date small";
        tdDate.textContent = formatDate(item.modified);

        const tdAct = document.createElement("td");
        tdAct.className = "col-actions";
        const bar = document.createElement("div");
        bar.className = "action-bar";
        bar.style.justifyContent = "flex-end";

        if (!item.isDir) {
          const dl = document.createElement("a");
          dl.className = "btn btn-sm btn-neutral";
          dl.textContent = "Download";
          dl.href = `/api/files/download?path=${encodeURIComponent(item.path)}`;
          bar.appendChild(dl);
        }

        const renBtn = document.createElement("button");
        renBtn.className = "btn btn-sm btn-neutral";
        renBtn.textContent = "Rename";
        renBtn.onclick = () => {
          promptModal({
            title: "Rename",
            label: "New name",
            initial: item.name,
            onSubmit: async (newName) => {
              const base = state.currentPath ? `${state.currentPath}/` : "";
              await api("/api/files/rename", { method: "POST", body: { from: item.path, to: base + newName } });
              toast("Renamed successfully", "success");
              loadFiles(state.currentPath);
            },
          });
        };

        const delBtn = document.createElement("button");
        delBtn.className = "btn btn-sm btn-danger";
        delBtn.textContent = "Delete";
        delBtn.onclick = () => {
          confirmModal({
            title: "Delete Entry",
            message: `Permanently delete "${item.name}"?`,
            okLabel: "Delete",
            onConfirm: async () => {
              await api("/api/files/delete", { method: "POST", body: { path: item.path } });
              toast(`Deleted ${item.name}`, "success");
              loadFiles(state.currentPath);
            },
          });
        };

        bar.append(renBtn, delBtn);
        tdAct.appendChild(bar);
        tr.append(tdName, tdSize, tdDate, tdAct);
        tbody.appendChild(tr);
      }
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function openEditor(path) {
    try {
      const data = await api(`/api/files/read?path=${encodeURIComponent(path)}`);
      state.editingPath = data.path;
      $("editor-title").textContent = data.name;
      $("editor-path").textContent = `/server-data/${data.path}`;
      $("editor-textarea").value = data.content;
      $("editor-modal").classList.remove("hidden");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function saveEditor() {
    if (!state.editingPath) return;
    try {
      await api("/api/files/write", {
        method: "POST",
        body: { path: state.editingPath, content: $("editor-textarea").value },
      });
      toast(`Saved ${state.editingPath}`, "success");
      loadFiles(state.currentPath);
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function uploadFiles(fileList) {
    for (const file of fileList) {
      const dest = state.currentPath ? `${state.currentPath}/${file.name}` : file.name;
      try {
        toast(`Uploading ${file.name}…`, "info");
        await api(`/api/files/upload?path=${encodeURIComponent(dest)}`, {
          method: "PUT",
          body: file,
          headers: { "Content-Type": "application/octet-stream" },
        });
        toast(`Uploaded ${file.name}`, "success");
      } catch (err) {
        toast(`Failed to upload ${file.name}: ${err.message}`, "error");
      }
    }
    loadFiles(state.currentPath);
  }

  // ===== Schedules Tab =====
  async function loadSchedules() {
    try {
      const data = await api("/api/schedules");
      const list = $("schedules-list");
      list.innerHTML = "";
      const items = data.schedules || [];
      if (items.length === 0) {
        const empty = document.createElement("div");
        empty.className = "card panel-card muted";
        empty.textContent = "No schedules configured yet. Click 'Create Schedule' to automate tasks.";
        list.appendChild(empty);
        return;
      }
      for (const s of items) {
        const card = document.createElement("div");
        card.className = "card schedule-card";

        const meta = document.createElement("div");
        meta.className = "schedule-meta";
        const title = document.createElement("div");
        title.className = "schedule-title";
        const titleText = document.createElement("span");
        titleText.textContent = s.name;
        const badge = document.createElement("span");
        badge.className = `badge ${s.enabled ? "badge-success" : "badge-neutral"}`;
        badge.textContent = s.enabled ? "Active" : "Paused";
        title.append(titleText, badge);

        const sub = document.createElement("div");
        sub.className = "schedule-sub";
        const actionDesc = s.action === "command" ? `Command: ${s.payload}` : s.action.toUpperCase();
        sub.textContent = `Every ${s.intervalMinutes} min · ${actionDesc} · Last run: ${formatDate(s.lastRun)}`;
        meta.append(title, sub);

        const bar = document.createElement("div");
        bar.className = "action-bar";

        const toggleBtn = document.createElement("button");
        toggleBtn.className = "btn btn-sm btn-neutral";
        toggleBtn.textContent = s.enabled ? "Pause" : "Enable";
        toggleBtn.onclick = async () => {
          await api("/api/schedules/toggle", { method: "POST", body: { id: s.id, enabled: !s.enabled } });
          loadSchedules();
        };

        const runBtn = document.createElement("button");
        runBtn.className = "btn btn-sm btn-primary";
        runBtn.textContent = "Run Now";
        runBtn.onclick = async () => {
          await api("/api/schedules/run", { method: "POST", body: { id: s.id } });
          toast(`Triggered '${s.name}'`, "success");
          setTimeout(loadSchedules, 500);
        };

        const delBtn = document.createElement("button");
        delBtn.className = "btn btn-sm btn-danger";
        delBtn.textContent = "Delete";
        delBtn.onclick = async () => {
          await api("/api/schedules/delete", { method: "POST", body: { id: s.id } });
          loadSchedules();
        };

        bar.append(toggleBtn, runBtn, delBtn);
        card.append(meta, bar);
        list.appendChild(card);
      }
    } catch (err) {
      toast(err.message, "error");
    }
  }

  // ===== Backups Tab =====
  async function loadBackups() {
    try {
      const data = await api("/api/backups");
      const tbody = $("backups-tbody");
      tbody.innerHTML = "";
      const items = data.backups || [];
      if (items.length === 0) {
        const tr = document.createElement("tr");
        const td = document.createElement("td");
        td.colSpan = 4;
        td.className = "muted";
        td.style.textAlign = "center";
        td.style.padding = "28px";
        td.textContent = "No backups created yet.";
        tr.appendChild(td);
        tbody.appendChild(tr);
        return;
      }
      for (const b of items) {
        const tr = document.createElement("tr");
        const tdName = document.createElement("td");
        const strong = document.createElement("strong");
        strong.textContent = b.name || b.filename;
        const sub = document.createElement("div");
        sub.className = "mono muted small";
        sub.textContent = b.filename;
        tdName.append(strong, sub);

        const tdSize = document.createElement("td");
        tdSize.className = "mono muted";
        tdSize.textContent = formatBytes(b.size);

        const tdDate = document.createElement("td");
        tdDate.className = "muted small";
        tdDate.textContent = formatDate(b.createdAt);

        const tdAct = document.createElement("td");
        tdAct.className = "col-actions";
        const bar = document.createElement("div");
        bar.className = "action-bar";
        bar.style.justifyContent = "flex-end";

        const dl = document.createElement("a");
        dl.className = "btn btn-sm btn-neutral";
        dl.textContent = "Download";
        dl.href = `/api/backups/download?id=${encodeURIComponent(b.id)}`;

        const restoreBtn = document.createElement("button");
        restoreBtn.className = "btn btn-sm btn-warn";
        restoreBtn.textContent = "Restore";
        restoreBtn.onclick = () => {
          confirmModal({
            title: "Restore Backup",
            message: `Replace all current files in server-data/ with "${b.name}"? Stop the server first.`,
            okLabel: "Restore",
            okClass: "btn-warn",
            onConfirm: async () => {
              await api("/api/backups/restore", { method: "POST", body: { id: b.id } });
              toast("Backup restored successfully", "success");
            },
          });
        };

        const delBtn = document.createElement("button");
        delBtn.className = "btn btn-sm btn-danger";
        delBtn.textContent = "Delete";
        delBtn.onclick = () => {
          confirmModal({
            title: "Delete Backup",
            message: `Permanently delete backup "${b.name}"?`,
            okLabel: "Delete",
            onConfirm: async () => {
              await api("/api/backups/delete", { method: "POST", body: { id: b.id } });
              toast("Backup deleted", "success");
              loadBackups();
            },
          });
        };

        bar.append(dl, restoreBtn, delBtn);
        tdAct.appendChild(bar);
        tr.append(tdName, tdSize, tdDate, tdAct);
        tbody.appendChild(tr);
      }
    } catch (err) {
      toast(err.message, "error");
    }
  }

  // ===== Properties Editor =====
  const PROP_FIELDS = [
    { key: "motd", label: "MOTD", type: "text" },
    { key: "max-players", label: "Max Players", type: "number" },
    { key: "gamemode", label: "Gamemode", type: "select", options: ["survival", "creative", "adventure", "spectator"] },
    { key: "difficulty", label: "Difficulty", type: "select", options: ["peaceful", "easy", "normal", "hard"] },
    { key: "online-mode", label: "Online Mode", type: "select", options: ["true", "false"] },
    { key: "pvp", label: "PvP", type: "select", options: ["true", "false"] },
    { key: "white-list", label: "Whitelist", type: "select", options: ["false", "true"] },
    { key: "allow-flight", label: "Allow Flight", type: "select", options: ["false", "true"] },
    { key: "allow-nether", label: "Allow Nether", type: "select", options: ["true", "false"] },
    { key: "view-distance", label: "View Distance", type: "number" },
    { key: "simulation-distance", label: "Simulation Distance", type: "number" },
    { key: "level-seed", label: "World Seed", type: "text" },
    { key: "server-port", label: "Server Port", type: "number" },
    { key: "hardcore", label: "Hardcore", type: "select", options: ["false", "true"] },
    { key: "enable-command-block", label: "Command Blocks", type: "select", options: ["false", "true"] },
  ];

  async function loadProperties() {
    try {
      const data = await api("/api/properties");
      state.propsData = data.properties || {};
      state.propsRawText = data.raw || Object.entries(state.propsData).map(([k, v]) => `${k}=${v}`).join("\n");
      const grid = $("props-visual-grid");
      grid.innerHTML = "";
      for (const f of PROP_FIELDS) {
        const wrap = document.createElement("div");
        const lbl = document.createElement("label");
        lbl.className = "field-label";
        lbl.textContent = f.label;
        let ctrl;
        if (f.type === "select") {
          ctrl = document.createElement("select");
          ctrl.className = "input";
          for (const opt of f.options) {
            const o = document.createElement("option");
            o.value = opt;
            o.textContent = opt;
            ctrl.appendChild(o);
          }
          ctrl.value = String(state.propsData[f.key] ?? f.options[0]);
        } else {
          ctrl = document.createElement("input");
          ctrl.className = "input";
          ctrl.type = f.type;
          ctrl.value = String(state.propsData[f.key] ?? "");
        }
        ctrl.dataset.propKey = f.key;
        wrap.append(lbl, ctrl);
        grid.appendChild(wrap);
      }
      $("props-raw-editor").value = state.propsRawText;
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function refreshTunnel() {
    try {
      state.tunnel = await api("/api/tunnel");
      renderTunnel();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  // ===== SSE Stream =====
  function connectSSE() {
    if (state.sse) {
      state.sse.close();
      state.sse = null;
    }
    const es = new EventSource("/api/events");
    state.sse = es;

    es.onopen = () => {
      $("sse-banner").classList.add("hidden");
    };
    es.onerror = () => {
      $("sse-banner").classList.remove("hidden");
    };
    es.addEventListener("status", (e) => {
      state.server = JSON.parse(e.data);
      renderStatus();
    });
    es.addEventListener("stats", (e) => {
      renderStats(JSON.parse(e.data));
    });
    es.addEventListener("console", (e) => {
      appendLog(JSON.parse(e.data));
    });
    es.addEventListener("console_clear", () => {
      state.logs = [];
      renderAllLogs();
    });
    es.addEventListener("tunnel", (e) => {
      state.tunnel = JSON.parse(e.data);
      renderTunnel();
    });
    es.addEventListener("install", (e) => {
      const data = JSON.parse(e.data);
      if (data.status === "done") {
        state.installOpenManual = false;
        toast(`Installed ${data.result.label}! Click Start to launch.`, "success");
        loadOverview();
      } else if (data.status === "error") {
        toast(`Install failed: ${data.message}`, "error");
      }
    });
  }

  // ===== Bootstrap & Auth =====
  function showLogin() {
    $("login-overlay").classList.remove("hidden");
    setTimeout(() => $("login-password").focus(), 40);
  }

  async function loadOverview() {
    const data = await api("/api/overview");
    state.config = data.config || {};
    state.server = data.server || state.server;
    state.java = data.java || {};
    state.codespace = data.codespace || {};
    state.tunnel = data.tunnel || state.tunnel;
    $("startup-cmd-preview").textContent = data.startupCommand || "";
    renderConfig();
    renderStatus();
    renderStats(data.stats);
    renderTunnel();
  }

  async function bootstrap() {
    try {
      const auth = await api("/api/auth/status");
      if (auth.authEnabled && !auth.authenticated) {
        showLogin();
        return;
      }
      $("login-overlay").classList.add("hidden");
      await loadOverview();
      state.logs = [];
      renderAllLogs();
      connectSSE();
      loadVersions($("setup-software").value);
    } catch (err) {
      toast(err.message || "Failed to initialize panel", "error");
    }
  }

  // ===== Wire Events =====
  function wireEvents() {
    // Tabs
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    // Login
    $("login-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      $("login-error").classList.add("hidden");
      try {
        await api("/api/auth/login", { method: "POST", body: { password: $("login-password").value } });
        $("login-password").value = "";
        bootstrap();
      } catch (err) {
        $("login-error").textContent = err.message;
        $("login-error").classList.remove("hidden");
      }
    });

    $("nav-logout-btn").addEventListener("click", async () => {
      await api("/api/auth/logout", { method: "POST" });
      if (state.sse) state.sse.close();
      showLogin();
    });

    // Power buttons
    const doPower = async (action) => {
      try {
        const res = await api("/api/power", { method: "POST", body: { action } });
        state.server = res.server;
        renderStatus();
      } catch (err) {
        toast(err.message, "error");
      }
    };
    $("btn-start").addEventListener("click", () => doPower("start"));
    $("btn-restart").addEventListener("click", () => doPower("restart"));
    $("btn-stop").addEventListener("click", () => doPower("stop"));
    $("btn-kill").addEventListener("click", () => {
      confirmModal({
        title: "Force Kill Server",
        message: "Force killing sends SIGKILL immediately and can corrupt unsaved chunks. Continue?",
        okLabel: "Kill Process",
        onConfirm: async () => doPower("kill"),
      });
    });

    // Address copy tiles
    $("tile-address").addEventListener("click", () => copyText($("stat-address").textContent, "Address copied"));
    $("nav-tunnel-chip").addEventListener("click", () => copyText(state.tunnel.publicAddress, "Tunnel address copied"));
    $("btn-copy-tunnel").addEventListener("click", () => copyText(state.tunnel.publicAddress, "Tunnel address copied"));
    $("btn-copy-cmd").addEventListener("click", () => copyText($("startup-cmd-preview").textContent, "Startup command copied"));

    // Setup wizard
    $("setup-software").addEventListener("change", (e) => loadVersions(e.target.value));
    $("setup-memory").addEventListener("input", (e) => {
      $("setup-memory-label").textContent = `${e.target.value} MB`;
    });
    $("setup-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!$("setup-eula").checked) {
        toast("Please accept the Minecraft EULA first", "warn");
        return;
      }
      try {
        const res = await api("/api/setup/install", {
          method: "POST",
          body: {
            software: $("setup-software").value,
            version: $("setup-version").value,
            memoryMb: parseInt($("setup-memory").value, 10),
            eulaAccepted: true,
          },
        });
        state.server = res.server;
        renderStatus();
        toast("Downloading server JAR — watch progress in the console!", "info");
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("btn-open-reinstall").addEventListener("click", () => {
      state.installOpenManual = true;
      switchTab("console");
      renderStatus();
    });

    // Console controls
    $("console-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const input = $("console-input");
      const cmd = input.value.trim();
      if (!cmd) return;
      state.cmdHistory.push(cmd);
      state.cmdHistIdx = state.cmdHistory.length;
      input.value = "";
      try {
        await api("/api/console/command", { method: "POST", body: { command: cmd } });
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("console-input").addEventListener("keydown", (e) => {
      if (e.key === "ArrowUp") {
        e.preventDefault();
        if (state.cmdHistIdx > 0) {
          state.cmdHistIdx -= 1;
          e.target.value = state.cmdHistory[state.cmdHistIdx];
        }
      } else if (e.key === "ArrowDown") {
        e.preventDefault();
        if (state.cmdHistIdx < state.cmdHistory.length - 1) {
          state.cmdHistIdx += 1;
          e.target.value = state.cmdHistory[state.cmdHistIdx];
        } else {
          state.cmdHistIdx = state.cmdHistory.length;
          e.target.value = "";
        }
      }
    });

    $("console-filter").addEventListener("input", (e) => {
      state.filterText = e.target.value;
      renderAllLogs();
    });
    $("btn-toggle-ts").addEventListener("click", (e) => {
      state.showTimestamps = !state.showTimestamps;
      e.target.classList.toggle("active", state.showTimestamps);
      renderAllLogs();
    });
    $("btn-toggle-scroll").addEventListener("click", (e) => {
      state.autoScroll = !state.autoScroll;
      e.target.classList.toggle("active", state.autoScroll);
    });
    $("btn-copy-logs").addEventListener("click", () => {
      copyText(state.logs.map((l) => l.line).join("\n"), "Console logs copied");
    });
    $("btn-clear-logs").addEventListener("click", async () => {
      await api("/api/console/clear", { method: "POST" });
    });

    // Files actions
    $("btn-file-mkdir").addEventListener("click", () => {
      promptModal({
        title: "New Directory",
        label: "Directory Name",
        placeholder: "plugins",
        okLabel: "Create",
        onSubmit: async (name) => {
          const dest = state.currentPath ? `${state.currentPath}/${name}` : name;
          await api("/api/files/mkdir", { method: "POST", body: { path: dest } });
          toast(`Created folder ${name}`, "success");
          loadFiles(state.currentPath);
        },
      });
    });

    $("btn-file-new").addEventListener("click", () => {
      promptModal({
        title: "New File",
        label: "Filename",
        placeholder: "ops.json",
        okLabel: "Create & Edit",
        onSubmit: async (name) => {
          const dest = state.currentPath ? `${state.currentPath}/${name}` : name;
          await api("/api/files/write", { method: "POST", body: { path: dest, content: "" } });
          await loadFiles(state.currentPath);
          openEditor(dest);
        },
      });
    });

    $("file-upload-input").addEventListener("change", (e) => {
      if (e.target.files.length) uploadFiles(e.target.files);
      e.target.value = "";
    });

    const dz = $("file-dropzone");
    dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("drag-over"); });
    dz.addEventListener("dragleave", () => dz.classList.remove("drag-over"));
    dz.addEventListener("drop", (e) => {
      e.preventDefault();
      dz.classList.remove("drag-over");
      if (e.dataTransfer.files.length) uploadFiles(e.dataTransfer.files);
    });

    // Editor modal
    $("editor-save-btn").addEventListener("click", saveEditor);
    $("editor-close-btn").addEventListener("click", () => $("editor-modal").classList.add("hidden"));
    $("editor-textarea").addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        saveEditor();
      }
    });

    // Schedules modal
    $("btn-new-schedule").addEventListener("click", () => {
      const wrap = document.createElement("div");
      wrap.innerHTML = `
        <label class="field-label">Name</label>
        <input id="sc-name" class="input" placeholder="Nightly Backup" />
        <label class="field-label" style="margin-top:10px">Action</label>
        <select id="sc-action" class="input">
          <option value="save">Save World (save-all)</option>
          <option value="backup">Create Backup</option>
          <option value="command">Run Console Command</option>
          <option value="restart">Restart Server</option>
        </select>
        <label class="field-label" style="margin-top:10px">Interval (minutes)</label>
        <input id="sc-interval" class="input mono" type="number" min="1" max="10080" value="60" />
        <label class="field-label" style="margin-top:10px">Command / Backup Label (optional)</label>
        <input id="sc-payload" class="input mono" placeholder="say Auto-saving world…" />
      `;
      openDialog({
        title: "Create Schedule",
        bodyEl: wrap,
        okLabel: "Create Schedule",
        onConfirm: async () => {
          await api("/api/schedules", {
            method: "POST",
            body: {
              name: $("sc-name").value.trim() || "New Schedule",
              action: $("sc-action").value,
              intervalMinutes: parseInt($("sc-interval").value, 10) || 60,
              payload: $("sc-payload").value.trim(),
              enabled: true,
            },
          });
          toast("Schedule created", "success");
          loadSchedules();
          return false;
        },
      });
    });

    // Backups
    $("btn-create-backup").addEventListener("click", () => {
      promptModal({
        title: "Create Backup",
        label: "Backup Name",
        initial: `backup-${new Date().toISOString().slice(0, 10)}`,
        okLabel: "Create Backup",
        onSubmit: async (name) => {
          toast("Creating backup archive…", "info");
          await api("/api/backups/create", { method: "POST", body: { name } });
          toast("Backup created!", "success");
          loadBackups();
        },
      });
    });

    // Tunnel
    $("btn-tunnel-install").addEventListener("click", async () => {
      try {
        await api("/api/tunnel/install", { method: "POST" });
        toast("Downloading playit.gg agent…", "info");
      } catch (err) {
        toast(err.message, "error");
      }
    });
    $("btn-tunnel-start").addEventListener("click", async () => {
      try {
        await api("/api/tunnel/start", { method: "POST" });
        toast("playit.gg tunnel starting…", "info");
      } catch (err) {
        toast(err.message, "error");
      }
    });
    $("btn-tunnel-stop").addEventListener("click", async () => {
      try {
        await api("/api/tunnel/stop", { method: "POST" });
        toast("playit.gg tunnel stopped", "info");
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Startup config save
    $("startup-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await api("/api/startup", {
          method: "POST",
          body: {
            serverName: $("st-name").value,
            description: $("st-desc").value,
            jarFile: $("st-jar").value,
            port: parseInt($("st-port").value, 10),
            memoryMb: parseInt($("st-maxmem").value, 10),
            minMemoryMb: parseInt($("st-minmem").value, 10),
            customJvmFlags: $("st-flags").value,
            useAikarFlags: $("st-aikar").checked,
            autoRestart: $("st-autorestart").checked,
            eulaAccepted: $("st-eula").checked,
          },
        });
        state.config = res.config;
        $("startup-cmd-preview").textContent = res.startupCommand;
        renderConfig();
        toast("Startup configuration saved", "success");
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // server.properties
    $("btn-props-toggle").addEventListener("click", () => {
      state.propsRawMode = !state.propsRawMode;
      $("props-visual-grid").classList.toggle("hidden", state.propsRawMode);
      $("props-raw-editor").classList.toggle("hidden", !state.propsRawMode);
      $("btn-props-toggle").textContent = state.propsRawMode ? "Visual Editor" : "Raw Editor";
    });
    $("btn-props-save").addEventListener("click", async () => {
      try {
        if (state.propsRawMode) {
          await api("/api/properties", { method: "POST", body: { raw: $("props-raw-editor").value } });
        } else {
          const properties = {};
          document.querySelectorAll("[data-prop-key]").forEach((el) => {
            properties[el.dataset.propKey] = el.value;
          });
          await api("/api/properties", { method: "POST", body: { properties } });
        }
        toast("Saved server.properties (restart server to apply)", "success");
        loadProperties();
        loadOverview();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Quick player actions
    document.querySelectorAll("[data-pcmd]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const player = $("player-name-input").value.trim();
        if (!player) {
          toast("Enter a Minecraft username first", "warn");
          return;
        }
        const cmd = `${btn.dataset.pcmd} ${player}`;
        try {
          await api("/api/console/command", { method: "POST", body: { command: cmd } });
          toast(`Sent: ${cmd}`, "success");
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });

    // Password protection
    $("password-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await api("/api/settings/password", {
          method: "POST",
          body: {
            currentPassword: $("pw-current").value,
            newPassword: $("pw-new").value,
          },
        });
        $("pw-current").value = "";
        $("pw-new").value = "";
        state.config.authEnabled = res.authEnabled;
        renderConfig();
        toast(res.authEnabled ? "Panel password enabled" : "Panel password disabled", "success");
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Danger zone
    $("btn-reset-world").addEventListener("click", () => {
      confirmModal({
        title: "Reset World",
        message: "This permanently deletes world, world_nether, and world_the_end. Plugins and configs are kept.",
        okLabel: "Reset World",
        requireText: "RESET",
        onConfirm: async (confirm) => {
          await api("/api/danger/reset-world", { method: "POST", body: { confirm } });
          toast("World reset complete", "success");
        },
      });
    });
    $("btn-wipe-server").addEventListener("click", () => {
      confirmModal({
        title: "Wipe Server Files",
        message: "This permanently deletes ALL files inside server-data/. Backups in .panel-data/backups/ are kept.",
        okLabel: "Wipe Everything",
        requireText: "WIPE",
        onConfirm: async (confirm) => {
          await api("/api/danger/wipe", { method: "POST", body: { confirm } });
          toast("Server files wiped", "success");
          loadOverview();
        },
      });
    });
  }

  wireEvents();
  bootstrap();
})();
