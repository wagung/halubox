import { api, getToken, setToken, setUnauthorizedHandler } from "./api.js";
import { SerialConsoleController, VncConsoleController } from "./console.js";

const state = {
  user: null,
  host: null,
  vms: [],
  pools: [],
  networks: [],
  view: "dashboard", // dashboard | vms | vm-detail | storage | networks | users
  selectedVmName: null,
  selectedVm: null,
  vmTab: "console", // console | cpu | memory | storage | network | snapshots | xml
  consoleType: "vnc", // vnc | serial
  vncCtrl: null,
  serialCtrl: null,
  pollTimer: null,
};

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function esc(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function fmtMb(mb) {
  if (mb >= 1024) return `${(mb / 1024).toFixed(1)} GiB`;
  return `${mb} MiB`;
}

function fmtUptime(sec) {
  if (!sec || sec <= 0) return "-";
  const d = Math.floor(sec / 86400);
  const h = Math.floor((sec % 86400) / 3600);
  const m = Math.floor((sec % 3600) / 60);
  if (d > 0) return `${d}h ${h}j ${m}m`;
  if (h > 0) return `${h}j ${m}m`;
  return `${m}m`;
}

function fmtDate(ts) {
  if (!ts) return "-";
  return new Date(ts * 1000).toLocaleString("id-ID", {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

function toast(message, type = "info") {
  const wrap = $("#toast-container");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = message;
  wrap.appendChild(el);
  setTimeout(() => el.remove(), 3800);
}

function disconnectConsoles() {
  if (state.vncCtrl) {
    state.vncCtrl.disconnect();
    state.vncCtrl = null;
  }
  if (state.serialCtrl) {
    state.serialCtrl.disconnect();
    state.serialCtrl = null;
  }
}

function stateBadge(st) {
  const labels = {
    running: "Running",
    paused: "Paused",
    shutoff: "Shut Off",
    crashed: "Crashed",
    pmsuspended: "Suspended",
    unknown: "Unknown",
  };
  const cls = st === "running" ? "running" : st === "paused" ? "paused" : st === "crashed" ? "danger" : "shutoff";
  return `<span class="badge badge-${cls}"><span class="status-dot ${st}"></span>${labels[st] || st}</span>`;
}

// ---------------- Data Loading ----------------
async function refreshGlobalData() {
  try {
    const [host, vms, pools, networks] = await Promise.all([
      api.getHost(),
      api.listVms(),
      api.listPools(),
      api.listNetworks(),
    ]);
    state.host = host;
    state.vms = vms;
    state.pools = pools;
    state.networks = networks;
    updateChrome();
    populateCreateVmOptions();
  } catch (err) {
    toast(`Gagal memuat data host: ${err.message}`, "error");
  }
}

function updateChrome() {
  if (!state.host) return;
  const h = state.host;
  const isDemo = h.mode === "demo";
  $("#sidebar-mode").textContent = isDemo ? "Demo Mode (Simulasi)" : h.hypervisor;
  const pill = $("#host-mode-pill");
  pill.textContent = isDemo ? "DEMO MODE (Tanpa Libvirt)" : `LIVE KVM • ${h.hostname}`;
  pill.className = `mode-pill ${isDemo ? "demo" : ""}`;

  $("#nav-vm-count").textContent = String(state.vms.length);

  const ramPct = h.memory_total_mb ? Math.round((h.memory_used_mb / h.memory_total_mb) * 100) : 0;
  $("#mini-cpu-pct").textContent = `${h.cpu_usage_pct}%`;
  $("#mini-cpu-bar").style.width = `${Math.min(100, h.cpu_usage_pct)}%`;
  $("#mini-ram-pct").textContent = `${ramPct}%`;
  $("#mini-ram-bar").style.width = `${Math.min(100, ramPct)}%`;

  // Sidebar VM list
  const listEl = $("#sidebar-vm-list");
  if (!state.vms.length) {
    listEl.innerHTML = `<div class="muted small">Belum ada VM.</div>`;
  } else {
    listEl.innerHTML = state.vms
      .map(
        (vm) => `
      <button class="sidebar-vm-item ${state.view === "vm-detail" && state.selectedVmName === vm.name ? "active" : ""}" data-open-vm="${esc(vm.name)}">
        <span class="status-dot ${vm.state}"></span>
        <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(vm.name)}</span>
      </button>`
      )
      .join("");
    $$("[data-open-vm]", listEl).forEach((btn) =>
      btn.addEventListener("click", () => openVmDetail(btn.dataset.openVm, "console"))
    );
  }
}

function populateCreateVmOptions() {
  for (const selId of ["#create-vm-pool", "#import-ova-pool"]) {
    const poolSel = $(selId);
    if (poolSel && state.pools.length) {
      const prev = poolSel.value;
      poolSel.innerHTML = state.pools
        .map((p) => `<option value="${esc(p.name)}">${esc(p.name)} (${p.available_gb} GB tersedia)</option>`)
        .join("");
      if (prev && state.pools.some((p) => p.name === prev)) poolSel.value = prev;
    }
  }

  const isoList = $("#iso-list");
  if (isoList) {
    const isos = [];
    for (const p of state.pools) {
      for (const v of p.volumes) {
        if (v.name.toLowerCase().endsWith(".iso") || v.format === "iso") {
          isos.push(v.path);
        }
      }
    }
    isoList.innerHTML = isos.map((path) => `<option value="${esc(path)}"></option>`).join("");
  }

  const netList = $("#net-list");
  if (netList) {
    netList.innerHTML = state.networks.map((n) => `<option value="${esc(n.name)}"></option>`).join("");
  }
}

// ---------------- Navigation ----------------
function setNavActive(viewName) {
  $$(".nav-item").forEach((el) => el.classList.toggle("active", el.dataset.view === viewName));
}

async function navigate(viewName) {
  disconnectConsoles();
  state.view = viewName;
  if (viewName !== "vm-detail") state.selectedVmName = null;
  setNavActive(viewName);
  updateChrome();
  await renderView();
}

async function openVmDetail(vmName, tab = "console") {
  disconnectConsoles();
  state.view = "vm-detail";
  state.selectedVmName = vmName;
  state.vmTab = tab;
  setNavActive("vms");
  updateChrome();
  await loadAndRenderVmDetail();
}

async function renderView() {
  if (state.view === "dashboard") {
    $("#page-title").textContent = "Dashboard Host KVM";
    renderDashboard();
  } else if (state.view === "vms") {
    $("#page-title").textContent = "Virtual Machines";
    renderVmList();
  } else if (state.view === "vm-detail") {
    await loadAndRenderVmDetail();
  } else if (state.view === "storage") {
    $("#page-title").textContent = "Storage Pools & Volumes";
    renderStoragePools();
  } else if (state.view === "networks") {
    $("#page-title").textContent = "Virtual Networks & Bridges";
    renderNetworks();
  } else if (state.view === "cluster") {
    $("#page-title").textContent = "HaluBox Cluster & Migrasi VM";
    await renderClusterView();
  } else if (state.view === "users") {
    $("#page-title").textContent = "Manajemen User & Role";
    await renderUsersView();
  } else if (state.view === "about") {
    $("#page-title").textContent = "Tentang HaluBox";
    renderAboutView();
  }
}

// ---------------- Dashboard View ----------------
function renderDashboard() {
  const h = state.host;
  if (!h) return;
  const ramPct = h.memory_total_mb ? Math.round((h.memory_used_mb / h.memory_total_mb) * 100) : 0;

  const demoBanner =
    h.mode === "demo"
      ? `
    <div class="card" style="margin-bottom:18px;border-color:rgba(245,158,11,0.5);background:rgba(245,158,11,0.08);">
      <div class="card-header" style="margin-bottom:8px;">
        <div class="card-title" style="color:#fbbf24;">⚠️ Berjalan dalam Demo Mode (Libvirt belum terhubung)</div>
        <button class="btn btn-warning btn-sm" id="btn-reconnect-libvirt">🔄 Coba Hubungkan ke Libvirt</button>
      </div>
      <div class="small" style="margin-bottom:6px;">
        URI Target: <span class="mono">${esc(h.libvirt_uri || "qemu:///system")}</span>
      </div>
      <div class="small mono" style="color:#fca5a5;margin-bottom:8px;">
        Penyebab: ${esc(h.libvirt_error || "Libvirt tidak tersedia")}
      </div>
      <div class="small muted">
        Pastikan di host Linux: <code>sudo apt install qemu-kvm libvirt-daemon-system python3-libvirt</code>, jalankan <code>sudo systemctl enable --now libvirtd</code>, dan jalankan layanan sebagai root atau user anggota grup <code>libvirt</code>.
      </div>
    </div>`
      : "";

  $("#main-content").innerHTML = `
    ${demoBanner}
    <div class="stats-grid">
      <div class="card">
        <div class="stat-label">Host CPU</div>
        <div class="stat-value">${h.cpu_usage_pct}%</div>
        <div class="stat-sub">${h.cpu_cores} Cores / ${h.cpu_threads} Threads</div>
        <div class="progress-bar"><div class="progress-fill" style="width:${Math.min(100, h.cpu_usage_pct)}%"></div></div>
      </div>
      <div class="card">
        <div class="stat-label">Memori RAM Host</div>
        <div class="stat-value">${fmtMb(h.memory_used_mb)}</div>
        <div class="stat-sub">dari ${fmtMb(h.memory_total_mb)} (${ramPct}%)</div>
        <div class="progress-bar"><div class="progress-fill ram" style="width:${Math.min(100, ramPct)}%"></div></div>
      </div>
      <div class="card">
        <div class="stat-label">Virtual Machines</div>
        <div class="stat-value">${h.vms_running} / ${h.vms_total}</div>
        <div class="stat-sub">Running: ${h.vms_running} • Paused: ${h.vms_paused} • Off: ${h.vms_shutoff}</div>
      </div>
      <div class="card">
        <div class="stat-label">Hypervisor &amp; Uptime</div>
        <div class="stat-value" style="font-size:18px;margin-top:10px;">${esc(h.hypervisor)}</div>
        <div class="stat-sub">Uptime: ${fmtUptime(h.uptime_seconds)}</div>
      </div>
    </div>

    <div class="card" style="margin-bottom:18px;">
      <div class="card-header">
        <div class="card-title">Informasi Server Host</div>
        <span class="mono muted">${esc(h.hostname)}</span>
      </div>
      <div class="small muted">Model CPU: <strong style="color:var(--text)">${esc(h.cpu_model)}</strong></div>
    </div>

    <div class="card">
      <div class="card-header">
        <div class="card-title">Ringkasan Virtual Machines</div>
        <button class="btn btn-primary btn-sm" id="dash-create-vm">+ Buat VM Baru</button>
      </div>
      ${buildVmTableHtml()}
    </div>
  `;

  $("#dash-create-vm")?.addEventListener("click", openCreateVmModal);
  $("#btn-reconnect-libvirt")?.addEventListener("click", async () => {
    try {
      await api.reconnectLibvirt();
      toast("Berhasil terhubung ke Libvirt KVM!", "success");
      await refreshGlobalData();
      await renderView();
    } catch (err) {
      toast(err.message, "error");
      await refreshGlobalData();
      renderDashboard();
    }
  });
  bindVmTableActions();
}

// ---------------- VM List View ----------------
function buildVmTableHtml() {
  if (!state.vms.length) {
    return `<div class="muted" style="padding:18px 0;">Belum ada Virtual Machine. Klik <b>Buat VM Baru</b> untuk memulai.</div>`;
  }
  return `
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Nama VM</th>
            <th>Status</th>
            <th>vCPU</th>
            <th>Memori</th>
            <th>IP Address</th>
            <th>VNC</th>
            <th>Aksi Cepat</th>
          </tr>
        </thead>
        <tbody>
          ${state.vms
            .map(
              (vm) => `
            <tr>
              <td>
                <a href="#" class="vm-link" data-vm-open="${esc(vm.name)}" style="color:#93c5fd;font-weight:600;text-decoration:none;">${esc(vm.name)}</a>
                <div class="small muted">${esc(vm.os_hint)}</div>
              </td>
              <td>${stateBadge(vm.state)}</td>
              <td>${vm.vcpus} vCPU <span class="muted small">(${vm.cpu_usage_pct}%)</span></td>
              <td>${fmtMb(vm.memory_mb)}</td>
              <td class="mono">${esc(vm.ip_address || "-")}</td>
              <td class="mono">${vm.vnc_port ? `:${vm.vnc_port}` : "-"}</td>
              <td>
                <div class="actions-row">
                  <button class="btn btn-primary btn-sm" data-vm-console="${esc(vm.name)}">Console</button>
                  ${
                    vm.state === "running"
                      ? `<button class="btn btn-warning btn-sm" data-vm-act="shutdown" data-vm-name="${esc(vm.name)}">Shutdown</button>`
                      : `<button class="btn btn-success btn-sm" data-vm-act="start" data-vm-name="${esc(vm.name)}">Start</button>`
                  }
                  <button class="btn btn-ghost btn-sm" data-vm-settings="${esc(vm.name)}">Pengaturan</button>
                </div>
              </td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>
    </div>
  `;
}

function bindVmTableActions() {
  $$("[data-vm-open]").forEach((el) =>
    el.addEventListener("click", (e) => {
      e.preventDefault();
      openVmDetail(el.dataset.vmOpen, "console");
    })
  );
  $$("[data-vm-console]").forEach((el) =>
    el.addEventListener("click", () => openVmDetail(el.dataset.vmConsole, "console"))
  );
  $$("[data-vm-settings]").forEach((el) =>
    el.addEventListener("click", () => openVmDetail(el.dataset.vmSettings, "cpu"))
  );
  $$("[data-vm-act]").forEach((el) =>
    el.addEventListener("click", async () => {
      const name = el.dataset.vmName;
      const act = el.dataset.vmAct;
      try {
        await api.vmAction(name, act);
        toast(`VM '${name}': perintah ${act} dikirim`, "success");
        await refreshGlobalData();
        await renderView();
      } catch (err) {
        toast(err.message, "error");
      }
    })
  );
}

function renderVmList() {
  $("#main-content").innerHTML = `
    <div class="card">
      <div class="card-header">
        <div class="card-title">Daftar Virtual Machines (${state.vms.length})</div>
        <div class="actions-row">
          <button class="btn btn-ghost btn-sm" id="vms-import-ova-btn">📦 Import OVA</button>
          <button class="btn btn-primary btn-sm" id="vms-create-btn">+ Buat VM Baru</button>
        </div>
      </div>
      ${buildVmTableHtml()}
    </div>
  `;
  $("#vms-create-btn")?.addEventListener("click", openCreateVmModal);
  $("#vms-import-ova-btn")?.addEventListener("click", openImportOvaModal);
  bindVmTableActions();
}

// ---------------- VM Detail View ----------------
async function loadAndRenderVmDetail() {
  if (!state.selectedVmName) return;
  try {
    state.selectedVm = await api.getVm(state.selectedVmName);
  } catch (err) {
    toast(err.message, "error");
    return navigate("vms");
  }
  const vm = state.selectedVm;
  $("#page-title").textContent = `VM: ${vm.name}`;

  $("#main-content").innerHTML = `
    <div class="card vm-header-card">
      <div class="vm-title-block">
        <div>
          <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
            <h2>${esc(vm.name)}</h2>
            ${stateBadge(vm.state)}
            <span class="badge ${vm.domain_type === "qemu" ? "badge-paused" : "badge-muted"}">${vm.domain_type === "qemu" ? "QEMU TCG" : "KVM"}</span>
            <span class="badge badge-muted">${esc(vm.arch || "x86_64")}</span>
            <span class="badge badge-muted">${(vm.firmware || "bios").toUpperCase()}</span>
            ${vm.hyperv_enabled ? `<span class="badge badge-running">Hyper-V</span>` : ""}
            ${vm.tpm_enabled ? `<span class="badge badge-running">TPM 2.0</span>` : ""}
            <span class="badge badge-muted">Video: ${esc(vm.video_model || "virtio")}</span>
          </div>
          <div class="small muted">${esc(vm.os_hint)} • ${vm.cpu.vcpus} vCPU • ${fmtMb(vm.memory.memory_mb)} RAM • UUID: <span class="mono">${esc(vm.uuid)}</span></div>
        </div>
      </div>
      <div class="actions-row">
        <button class="btn btn-success btn-sm" id="act-start" ${vm.state === "running" ? "disabled" : ""}>▶ Start</button>
        <button class="btn btn-warning btn-sm" id="act-reboot" ${vm.state !== "running" ? "disabled" : ""}>↻ Reboot</button>
        <button class="btn btn-ghost btn-sm" id="act-pause" ${vm.state === "shutoff" ? "disabled" : ""}>${vm.state === "paused" ? "▶ Resume" : "⏸ Pause"}</button>
        <button class="btn btn-warning btn-sm" id="act-shutdown" ${vm.state !== "running" ? "disabled" : ""}>⏻ Shutdown</button>
        <button class="btn btn-danger btn-sm" id="act-forceoff" ${vm.state === "shutoff" ? "disabled" : ""}>⏹ Force Off</button>
        <button class="btn btn-ghost btn-sm" id="act-autostart">Autostart: ${vm.autostart ? "ON" : "OFF"}</button>
        <button class="btn btn-danger btn-sm" id="act-delete">🗑 Hapus</button>
      </div>
    </div>

    <div class="tabs">
      <button class="tab-btn ${state.vmTab === "console" ? "active" : ""}" data-tab="console">🖥️ Console Web</button>
      <button class="tab-btn ${state.vmTab === "cpu" ? "active" : ""}" data-tab="cpu">⚙️ CPU</button>
      <button class="tab-btn ${state.vmTab === "memory" ? "active" : ""}" data-tab="memory">🧠 Memori</button>
      <button class="tab-btn ${state.vmTab === "storage" ? "active" : ""}" data-tab="storage">💾 Penyimpanan</button>
      <button class="tab-btn ${state.vmTab === "network" ? "active" : ""}" data-tab="network">🌐 Jaringan</button>
      <button class="tab-btn ${state.vmTab === "snapshots" ? "active" : ""}" data-tab="snapshots">📸 Snapshots</button>
      <button class="tab-btn ${state.vmTab === "xml" ? "active" : ""}" data-tab="xml">📄 XML</button>
    </div>

    <div id="vm-tab-body"></div>
  `;

  // Bind power actions
  const runAct = async (act) => {
    try {
      await api.vmAction(vm.name, act);
      toast(`Perintah '${act}' berhasil dijalankan pada ${vm.name}`, "success");
      await refreshGlobalData();
      await loadAndRenderVmDetail();
    } catch (err) {
      toast(err.message, "error");
    }
  };

  $("#act-start").onclick = () => runAct("start");
  $("#act-reboot").onclick = () => runAct("reboot");
  $("#act-pause").onclick = () => runAct(vm.state === "paused" ? "resume" : "pause");
  $("#act-shutdown").onclick = () => runAct("shutdown");
  $("#act-forceoff").onclick = () => runAct("force_off");
  $("#act-autostart").onclick = () => runAct(vm.autostart ? "autostart_off" : "autostart_on");
  $("#act-delete").onclick = async () => {
    const ok = window.confirm(`Hapus VM '${vm.name}'?`);
    if (!ok) return;
    const delDisk = window.confirm("Apakah file disk penyimpanan VM ini juga ingin dihapus?");
    try {
      await api.deleteVm(vm.name, delDisk);
      toast(`VM '${vm.name}' telah dihapus`, "success");
      await refreshGlobalData();
      await navigate("vms");
    } catch (err) {
      toast(err.message, "error");
    }
  };

  $$(".tab-btn").forEach((btn) =>
    btn.addEventListener("click", async () => {
      disconnectConsoles();
      state.vmTab = btn.dataset.tab;
      await loadAndRenderVmDetail();
    })
  );

  // Render active tab
  if (state.vmTab === "console") renderVmConsoleTab(vm);
  else if (state.vmTab === "cpu") renderVmCpuTab(vm);
  else if (state.vmTab === "memory") renderVmMemoryTab(vm);
  else if (state.vmTab === "storage") renderVmStorageTab(vm);
  else if (state.vmTab === "network") renderVmNetworkTab(vm);
  else if (state.vmTab === "snapshots") await renderVmSnapshotsTab(vm);
  else if (state.vmTab === "xml") await renderVmXmlTab(vm);
}

// --- Tab 1: Console (VNC + Serial) ---
function renderVmConsoleTab(vm) {
  const isVnc = state.consoleType === "vnc";
  $("#vm-tab-body").innerHTML = `
    <div class="console-toolbar">
      <div class="actions-row">
        <button class="btn btn-sm ${isVnc ? "btn-primary" : "btn-ghost"}" id="btn-mode-vnc">VNC Graphical</button>
        <button class="btn btn-sm ${!isVnc ? "btn-primary" : "btn-ghost"}" id="btn-mode-serial">Serial Console (TTY)</button>
        <span class="badge badge-muted" id="console-status">Menyiapkan...</span>
      </div>
      <div class="actions-row">
        <button class="btn btn-ghost btn-sm" id="btn-console-reconnect">↻ Hubungkan Ulang</button>
        ${
          isVnc
            ? `
          <button class="btn btn-warning btn-sm" id="btn-ctrl-alt-del">Ctrl+Alt+Del</button>
          <button class="btn btn-ghost btn-sm" id="btn-vnc-scale">Skala: Fit</button>
          <button class="btn btn-ghost btn-sm" id="btn-vnc-shot">📷 Screenshot</button>
          <button class="btn btn-ghost btn-sm" id="btn-vnc-full">⛶ Fullscreen</button>
        `
            : ""
        }
      </div>
    </div>
    <div class="console-viewport">
      ${
        isVnc
          ? `<div id="vnc-screen"></div>`
          : `<div id="serial-screen" class="serial-terminal" tabindex="0"></div>`
      }
    </div>
  `;

  const setStatus = (text, cls) => {
    const el = $("#console-status");
    if (!el) return;
    el.textContent = text;
    el.className = `badge badge-${cls}`;
  };

  $("#btn-mode-vnc").onclick = () => {
    disconnectConsoles();
    state.consoleType = "vnc";
    renderVmConsoleTab(vm);
  };
  $("#btn-mode-serial").onclick = () => {
    disconnectConsoles();
    state.consoleType = "serial";
    renderVmConsoleTab(vm);
  };

  if (isVnc) {
    state.vncCtrl = new VncConsoleController($("#vnc-screen"), setStatus);
    state.vncCtrl.connect(vm, state.host?.mode === "demo");

    $("#btn-console-reconnect").onclick = () => state.vncCtrl.connect(vm, state.host?.mode === "demo");
    $("#btn-ctrl-alt-del").onclick = () => {
      state.vncCtrl.sendCtrlAltDel();
      toast("Sinyal Ctrl+Alt+Del dikirim ke VM", "info");
    };
    $("#btn-vnc-scale").onclick = () => {
      const scaled = state.vncCtrl.toggleScale();
      $("#btn-vnc-scale").textContent = `Skala: ${scaled ? "Fit" : "1:1"}`;
    };
    $("#btn-vnc-shot").onclick = () => {
      if (!state.vncCtrl.takeScreenshot(vm.name)) {
        toast("Canvas VNC belum siap untuk screenshot", "error");
      }
    };
    $("#btn-vnc-full").onclick = () => state.vncCtrl.toggleFullscreen();
  } else {
    state.serialCtrl = new SerialConsoleController($("#serial-screen"), setStatus);
    state.serialCtrl.connect(vm);
    $("#btn-console-reconnect").onclick = () => state.serialCtrl.connect(vm);
  }
}

// --- Tab 2: CPU ---
function renderVmCpuTab(vm) {
  const c = vm.cpu;
  $("#vm-tab-body").innerHTML = `
    <div class="two-col">
      <div class="card">
        <div class="card-header">
          <div class="card-title">Pengaturan CPU &amp; Topologi</div>
          <span class="small muted">Berlaku penuh setelah restart VM</span>
        </div>
        <form id="form-cpu">
          <div class="form-grid">
            <div class="form-group">
              <label>Jumlah vCPU Aktif</label>
              <input type="number" name="vcpus" min="1" max="256" value="${c.vcpus}" required />
            </div>
            <div class="form-group">
              <label>Maksimum vCPU (Hotplug Limit)</label>
              <input type="number" name="max_vcpus" min="1" max="256" value="${c.max_vcpus}" required />
            </div>
            <div class="form-group span-2">
              <label>Mode CPU</label>
              <select name="mode">
                <option value="host-passthrough" ${c.mode === "host-passthrough" ? "selected" : ""}>host-passthrough (Expose CPU Host langsung — Performa terbaik)</option>
                <option value="host-model" ${c.mode === "host-model" ? "selected" : ""}>host-model (Kompatibilitas migrasi baik)</option>
                <option value="custom" ${c.mode === "custom" ? "selected" : ""}>custom (Generic qemu64)</option>
              </select>
            </div>
            <div class="form-group">
              <label>Sockets</label>
              <input type="number" name="sockets" min="1" max="16" value="${c.sockets}" required />
            </div>
            <div class="form-group">
              <label>Cores per Socket</label>
              <input type="number" name="cores" min="1" max="128" value="${c.cores}" required />
            </div>
            <div class="form-group">
              <label>Threads per Core</label>
              <input type="number" name="threads" min="1" max="4" value="${c.threads}" required />
            </div>
          </div>
          <div style="margin-top:18px;">
            <button type="submit" class="btn btn-primary">Simpan Pengaturan CPU</button>
          </div>
        </form>
      </div>

      <div class="card">
        <div class="card-header">
          <div class="card-title">🪟 Optimasi Khusus Windows KVM</div>
        </div>
        <div class="small muted" style="margin-bottom:12px;">
          Terapkan Hyper-V Enlightenments, <code>hypervclock</code> (localtime), USB Tablet, QEMU Guest Agent, dan driver display optimal agar Windows 10/11/Server berjalan ringan dan responsif.
        </div>
        <form id="form-win-opt">
          <div class="form-group" style="margin-bottom:10px;">
            <label>Model Display Video</label>
            <select name="video_model">
              <option value="qxl" ${vm.video_model === "qxl" ? "selected" : ""}>QXL (Disarankan untuk Windows)</option>
              <option value="vga" ${vm.video_model === "vga" ? "selected" : ""}>VGA (Kompatibilitas maksimal)</option>
              <option value="virtio" ${vm.video_model === "virtio" ? "selected" : ""}>VirtIO-GPU (Butuh driver virtio-win)</option>
            </select>
          </div>
          <div class="checkbox-row" style="flex-direction:column;gap:8px;margin-bottom:14px;">
            <label class="checkbox-label">
              <input type="checkbox" name="enable_hyperv" ${vm.hyperv_enabled ? "checked" : ""} /> Aktifkan Hyper-V Enlightenments &amp; KVM Hidden
            </label>
            <label class="checkbox-label">
              <input type="checkbox" name="clock_localtime" checked /> Gunakan Clock Localtime + Hyper-V Timer
            </label>
            <label class="checkbox-label">
              <input type="checkbox" name="enable_tpm" ${vm.tpm_enabled ? "checked" : ""} /> Aktifkan TPM 2.0 (swtpm — Wajib Windows 11)
            </label>
          </div>
          <button type="submit" class="btn btn-primary btn-block">⚡ Terapkan Optimasi Windows</button>
        </form>
      </div>
    </div>
  `;

  $("#form-win-opt").onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      await api.optimizeWindows(vm.name, {
        enable_hyperv: fd.get("enable_hyperv") === "on",
        clock_localtime: fd.get("clock_localtime") === "on",
        enable_tpm: fd.get("enable_tpm") === "on",
        video_model: fd.get("video_model"),
      });
      toast("Optimasi Windows diterapkan! Restart VM agar perubahan aktif penuh.", "success");
      await loadAndRenderVmDetail();
    } catch (err) {
      toast(err.message, "error");
    }
  };

  $("#form-cpu").onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const payload = {
      vcpus: Number(fd.get("vcpus")),
      max_vcpus: Number(fd.get("max_vcpus")),
      sockets: Number(fd.get("sockets")),
      cores: Number(fd.get("cores")),
      threads: Number(fd.get("threads")),
      mode: fd.get("mode"),
    };
    try {
      await api.updateCpu(vm.name, payload);
      toast("Pengaturan CPU berhasil diperbarui", "success");
      await refreshGlobalData();
      await loadAndRenderVmDetail();
    } catch (err) {
      toast(err.message, "error");
    }
  };
}

// --- Tab 3: Memory ---
function renderVmMemoryTab(vm) {
  const m = vm.memory;
  $("#vm-tab-body").innerHTML = `
    <div class="card" style="max-width:720px;">
      <div class="card-header">
        <div class="card-title">Pengaturan Memori (RAM)</div>
        <span class="small muted">Saat ini terpakai: ${fmtMb(vm.memory_used_mb)} / ${fmtMb(m.memory_mb)}</span>
      </div>
      <form id="form-memory">
        <div class="form-grid">
          <div class="form-group">
            <label>Alokasi Memori Aktif (MiB)</label>
            <input type="number" name="memory_mb" min="128" max="1048576" step="128" value="${m.memory_mb}" required />
            <span class="small muted">Contoh: 1024 = 1 GiB, 4096 = 4 GiB, 8192 = 8 GiB</span>
          </div>
          <div class="form-group">
            <label>Maksimum Memori (MiB)</label>
            <input type="number" name="max_memory_mb" min="128" max="1048576" step="128" value="${m.max_memory_mb}" required />
          </div>
        </div>
        <div class="checkbox-row">
          <label class="checkbox-label">
            <input type="checkbox" name="ballooning" ${m.ballooning ? "checked" : ""} /> Aktifkan VirtIO Memory Ballooning
          </label>
          <label class="checkbox-label">
            <input type="checkbox" name="hugepages" ${m.hugepages ? "checked" : ""} /> Gunakan Hugepages (Performa Tinggi)
          </label>
        </div>
        <div style="margin-top:18px;">
          <button type="submit" class="btn btn-primary">Simpan Pengaturan Memori</button>
        </div>
      </form>
    </div>
  `;

  $("#form-memory").onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const payload = {
      memory_mb: Number(fd.get("memory_mb")),
      max_memory_mb: Number(fd.get("max_memory_mb")),
      ballooning: fd.get("ballooning") === "on",
      hugepages: fd.get("hugepages") === "on",
    };
    try {
      await api.updateMemory(vm.name, payload);
      toast("Pengaturan Memori berhasil diperbarui", "success");
      await refreshGlobalData();
      await loadAndRenderVmDetail();
    } catch (err) {
      toast(err.message, "error");
    }
  };
}

// --- Tab 4: Storage ---
function renderVmStorageTab(vm) {
  const poolOpts = state.pools
    .map((p) => `<option value="${esc(p.name)}">${esc(p.name)} (${p.available_gb} GB)</option>`)
    .join("");

  $("#vm-tab-body").innerHTML = `
    <div class="two-col">
      <div class="card">
        <div class="card-header">
          <div class="card-title">Perangkat Disk &amp; CD-ROM</div>
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Target</th>
                <th>Tipe / Bus</th>
                <th>Format</th>
                <th>Ukuran</th>
                <th>Sumber File</th>
                <th>Aksi</th>
              </tr>
            </thead>
            <tbody>
              ${vm.disks
                .map(
                  (d) => `
                <tr>
                  <td class="mono"><strong>${esc(d.target)}</strong></td>
                  <td>${esc(d.device)} / ${esc(d.bus)}</td>
                  <td class="mono">${esc(d.format)}</td>
                  <td>${d.size_gb ? `${d.size_gb} GB` : "-"}</td>
                  <td class="mono small" style="max-width:220px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${esc(d.source || "")}">${esc(d.source || "(Kosong)")}</td>
                  <td>
                    <div class="actions-row">
                      ${
                        d.device === "disk"
                          ? `<button class="btn btn-ghost btn-sm" data-disk-resize="${esc(d.target)}" data-disk-size="${d.size_gb || 20}">Resize</button>`
                          : `<button class="btn btn-ghost btn-sm" data-iso-change="${esc(d.target)}">Mount/Eject ISO</button>`
                      }
                      <button class="btn btn-danger btn-sm" data-disk-detach="${esc(d.target)}">Lepas</button>
                    </div>
                  </td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <div class="card-title">Tambah Disk Baru</div>
        </div>
        <form id="form-attach-disk">
          <div class="form-group" style="margin-bottom:10px;">
            <label>Storage Pool</label>
            <select name="pool">${poolOpts || `<option value="default">default</option>`}</select>
          </div>
          <div class="inline-2" style="margin-bottom:10px;">
            <div class="form-group">
              <label>Ukuran (GB)</label>
              <input type="number" name="size_gb" min="1" max="16384" value="20" required />
            </div>
            <div class="form-group">
              <label>Format</label>
              <select name="format">
                <option value="qcow2" selected>qcow2</option>
                <option value="raw">raw</option>
              </select>
            </div>
          </div>
          <div class="inline-2" style="margin-bottom:10px;">
            <div class="form-group">
              <label>Bus</label>
              <select name="bus">
                <option value="virtio" selected>virtio</option>
                <option value="scsi">scsi</option>
                <option value="sata">sata</option>
                <option value="ide">ide</option>
              </select>
            </div>
            <div class="form-group">
              <label>Cache Mode</label>
              <select name="cache">
                <option value="none" selected>none</option>
                <option value="writeback">writeback</option>
                <option value="writethrough">writethrough</option>
                <option value="default">default</option>
              </select>
            </div>
          </div>
          <div class="form-group" style="margin-bottom:14px;">
            <label>Path Disk Existing (Kosongkan untuk buat baru)</label>
            <input type="text" name="source_path" placeholder="/var/lib/libvirt/images/data.qcow2" />
          </div>
          <button type="submit" class="btn btn-primary btn-block">+ Pasang Disk ke VM</button>
        </form>
      </div>
    </div>
  `;

  $("#form-attach-disk").onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      await api.attachDisk(vm.name, {
        device: "disk",
        pool: fd.get("pool"),
        size_gb: Number(fd.get("size_gb")),
        format: fd.get("format"),
        bus: fd.get("bus"),
        cache: fd.get("cache"),
        source_path: fd.get("source_path") || null,
      });
      toast("Disk baru berhasil dipasang", "success");
      await refreshGlobalData();
      await loadAndRenderVmDetail();
    } catch (err) {
      toast(err.message, "error");
    }
  };

  $$("[data-disk-detach]").forEach((btn) =>
    btn.addEventListener("click", async () => {
      const target = btn.dataset.diskDetach;
      if (!window.confirm(`Lepas disk '${target}' dari VM '${vm.name}'?`)) return;
      try {
        await api.detachDisk(vm.name, target);
        toast(`Disk '${target}' dilepas`, "success");
        await loadAndRenderVmDetail();
      } catch (err) {
        toast(err.message, "error");
      }
    })
  );

  $$("[data-disk-resize]").forEach((btn) =>
    btn.addEventListener("click", async () => {
      const target = btn.dataset.diskResize;
      const cur = btn.dataset.diskSize;
      const val = window.prompt(`Masukkan ukuran baru (GB) untuk disk '${target}' (saat ini ${cur} GB):`, String(Number(cur) + 10));
      if (!val) return;
      try {
        await api.resizeDisk(vm.name, target, Number(val));
        toast(`Disk '${target}' diperbesar menjadi ${val} GB`, "success");
        await refreshGlobalData();
        await loadAndRenderVmDetail();
      } catch (err) {
        toast(err.message, "error");
      }
    })
  );

  $$("[data-iso-change]").forEach((btn) =>
    btn.addEventListener("click", async () => {
      const target = btn.dataset.isoChange;
      const val = window.prompt(
        `Masukkan path file ISO untuk CD-ROM '${target}' (kosongkan untuk Eject):`,
        "/var/lib/libvirt/iso/ubuntu-24.04.1-live-server-amd64.iso"
      );
      if (val === null) return;
      try {
        await api.mountIso(vm.name, target, val.trim() || null);
        toast(val.trim() ? `ISO dipasang ke ${target}` : `ISO dikeluarkan dari ${target}`, "success");
        await loadAndRenderVmDetail();
      } catch (err) {
        toast(err.message, "error");
      }
    })
  );
}

// --- Tab 5: Network ---
function renderVmNetworkTab(vm) {
  const netOpts = state.networks
    .map((n) => `<option value="${esc(n.name)}">${esc(n.name)} (${n.forward_mode})</option>`)
    .join("");

  $("#vm-tab-body").innerHTML = `
    <div class="two-col">
      <div class="card">
        <div class="card-header">
          <div class="card-title">Antarmuka Jaringan (NIC)</div>
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>MAC Address</th>
                <th>Tipe &amp; Sumber</th>
                <th>Model</th>
                <th>IP Address</th>
                <th>Link</th>
                <th>Aksi</th>
              </tr>
            </thead>
            <tbody>
              ${vm.networks
                .map(
                  (n) => `
                <tr>
                  <td class="mono">${esc(n.mac)}</td>
                  <td>${esc(n.type)}: <strong>${esc(n.source)}</strong></td>
                  <td class="mono">${esc(n.model)}</td>
                  <td class="mono">${esc(n.ip_address || "-")}</td>
                  <td>
                    <span class="badge ${n.link_state === "up" ? "badge-running" : "badge-shutoff"}">${n.link_state.toUpperCase()}</span>
                  </td>
                  <td>
                    <div class="actions-row">
                      <button class="btn btn-ghost btn-sm" data-nic-toggle="${esc(n.mac)}" data-nic-state="${n.link_state}">
                        ${n.link_state === "up" ? "Putus Link" : "Sambung Link"}
                      </button>
                      <button class="btn btn-danger btn-sm" data-nic-detach="${esc(n.mac)}">Hapus</button>
                    </div>
                  </td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <div class="card-title">Tambah NIC Baru</div>
        </div>
        <form id="form-attach-nic">
          <div class="form-group" style="margin-bottom:10px;">
            <label>Tipe Koneksi</label>
            <select name="type">
              <option value="network" selected>Virtual Network (libvirt)</option>
              <option value="bridge">Host Bridge (br0, dll)</option>
            </select>
          </div>
          <div class="form-group" style="margin-bottom:10px;">
            <label>Sumber Network / Nama Bridge</label>
            <input type="text" name="source" value="default" list="net-list" required />
          </div>
          <div class="form-group" style="margin-bottom:10px;">
            <label>Model Perangkat</label>
            <select name="model">
              <option value="virtio" selected>virtio (Performa Terbaik)</option>
              <option value="e1000-82545em">e1000-82545em (Optimal OS X x86)</option>
              <option value="vmxnet3">vmxnet3 (OS X / VMware)</option>
              <option value="e1000e">e1000e (Langsung jalan di Windows)</option>
              <option value="e1000">e1000</option>
              <option value="rtl8139">rtl8139</option>
            </select>
          </div>
          <div class="form-group" style="margin-bottom:14px;">
            <label>MAC Address (Opsional, otomatis jika kosong)</label>
            <input type="text" name="mac" placeholder="52:54:00:xx:xx:xx" />
          </div>
          <button type="submit" class="btn btn-primary btn-block">+ Tambah NIC ke VM</button>
        </form>
      </div>
    </div>
  `;

  $("#form-attach-nic").onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      await api.attachNic(vm.name, {
        type: fd.get("type"),
        source: fd.get("source"),
        model: fd.get("model"),
        mac: fd.get("mac") || null,
      });
      toast("NIC baru berhasil ditambahkan", "success");
      await loadAndRenderVmDetail();
    } catch (err) {
      toast(err.message, "error");
    }
  };

  $$("[data-nic-toggle]").forEach((btn) =>
    btn.addEventListener("click", async () => {
      const mac = btn.dataset.nicToggle;
      const next = btn.dataset.nicState === "up" ? "down" : "up";
      try {
        await api.updateNic(vm.name, mac, { link_state: next });
        toast(`Status link NIC ${mac} diubah ke ${next.toUpperCase()}`, "success");
        await loadAndRenderVmDetail();
      } catch (err) {
        toast(err.message, "error");
      }
    })
  );

  $$("[data-nic-detach]").forEach((btn) =>
    btn.addEventListener("click", async () => {
      const mac = btn.dataset.nicDetach;
      if (!window.confirm(`Hapus NIC ${mac} dari VM '${vm.name}'?`)) return;
      try {
        await api.detachNic(vm.name, mac);
        toast(`NIC ${mac} dihapus`, "success");
        await loadAndRenderVmDetail();
      } catch (err) {
        toast(err.message, "error");
      }
    })
  );
}

// --- Tab 6: Snapshots ---
async function renderVmSnapshotsTab(vm) {
  $("#vm-tab-body").innerHTML = `<div class="loading-box">Memuat daftar snapshot...</div>`;
  let snaps = [];
  try {
    snaps = await api.listSnapshots(vm.name);
  } catch (err) {
    $("#vm-tab-body").innerHTML = `<div class="card">${esc(err.message)}</div>`;
    return;
  }

  $("#vm-tab-body").innerHTML = `
    <div class="two-col">
      <div class="card">
        <div class="card-header">
          <div class="card-title">Daftar Snapshot VM (${snaps.length})</div>
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Nama Snapshot</th>
                <th>Status VM</th>
                <th>Waktu Dibuat</th>
                <th>Deskripsi</th>
                <th>Aksi</th>
              </tr>
            </thead>
            <tbody>
              ${
                snaps.length
                  ? snaps
                      .map(
                        (s) => `
                  <tr>
                    <td>
                      <strong>${esc(s.name)}</strong>
                      ${s.is_current ? `<span class="badge badge-running" style="margin-left:6px;">Current</span>` : ""}
                    </td>
                    <td>${stateBadge(s.state)}</td>
                    <td class="small muted">${fmtDate(s.created_at)}</td>
                    <td class="small">${esc(s.description || "-")}</td>
                    <td>
                      <div class="actions-row">
                        <button class="btn btn-warning btn-sm" data-snap-revert="${esc(s.name)}">↺ Revert</button>
                        <button class="btn btn-danger btn-sm" data-snap-del="${esc(s.name)}">Hapus</button>
                      </div>
                    </td>
                  </tr>`
                      )
                      .join("")
                  : `<tr><td colspan="5" class="muted">Belum ada snapshot untuk VM ini.</td></tr>`
              }
            </tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <div class="card-title">Buat Snapshot Baru</div>
        </div>
        <form id="form-create-snap">
          <div class="form-group" style="margin-bottom:10px;">
            <label>Nama Snapshot *</label>
            <input type="text" name="name" required pattern="[a-zA-Z0-9._-]+" placeholder="misal: before-upgrade-v2" />
          </div>
          <div class="form-group" style="margin-bottom:14px;">
            <label>Deskripsi (Opsional)</label>
            <input type="text" name="description" placeholder="Catatan perubahan sebelum snapshot..." />
          </div>
          <button type="submit" class="btn btn-primary btn-block">📸 Ambil Snapshot Sekarang</button>
          <div class="small muted" style="margin-top:10px;">
            Catatan: Snapshot internal memerlukan disk berformat <b>qcow2</b>.
          </div>
        </form>
      </div>
    </div>
  `;

  $("#form-create-snap").onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      await api.createSnapshot(vm.name, {
        name: String(fd.get("name")).trim(),
        description: String(fd.get("description") || "").trim(),
      });
      toast("Snapshot berhasil dibuat", "success");
      await renderVmSnapshotsTab(vm);
    } catch (err) {
      toast(err.message, "error");
    }
  };

  $$("[data-snap-revert]").forEach((btn) =>
    btn.addEventListener("click", async () => {
      const snapName = btn.dataset.snapRevert;
      if (!window.confirm(`Kembalikan (Revert) VM '${vm.name}' ke snapshot '${snapName}'? Perubahan setelah snapshot akan hilang.`)) return;
      try {
        await api.revertSnapshot(vm.name, snapName);
        toast(`VM dikembalikan ke snapshot '${snapName}'`, "success");
        await refreshGlobalData();
        await loadAndRenderVmDetail();
      } catch (err) {
        toast(err.message, "error");
      }
    })
  );

  $$("[data-snap-del]").forEach((btn) =>
    btn.addEventListener("click", async () => {
      const snapName = btn.dataset.snapDel;
      if (!window.confirm(`Hapus snapshot '${snapName}'?`)) return;
      try {
        await api.deleteSnapshot(vm.name, snapName);
        toast(`Snapshot '${snapName}' dihapus`, "success");
        await renderVmSnapshotsTab(vm);
      } catch (err) {
        toast(err.message, "error");
      }
    })
  );
}

// --- Tab 7: XML ---
async function renderVmXmlTab(vm) {
  $("#vm-tab-body").innerHTML = `<div class="loading-box">Memuat XML domain...</div>`;
  try {
    const xml = await api.getVmXml(vm.name);
    $("#vm-tab-body").innerHTML = `
      <div class="card">
        <div class="card-header">
          <div class="card-title">Konfigurasi Libvirt Domain XML</div>
          <button class="btn btn-primary btn-sm" id="btn-save-xml">Simpan XML</button>
        </div>
        <textarea id="xml-editor" class="xml-editor">${esc(xml)}</textarea>
      </div>
    `;
    $("#btn-save-xml").onclick = async () => {
      try {
        await api.updateVmXml(vm.name, $("#xml-editor").value);
        toast("XML domain berhasil disimpan", "success");
        await loadAndRenderVmDetail();
      } catch (err) {
        toast(err.message, "error");
      }
    };
  } catch (err) {
    $("#vm-tab-body").innerHTML = `<div class="card">${esc(err.message)}</div>`;
  }
}

// ---------------- Storage Pools View ----------------
function renderStoragePools() {
  const defaultIsoPool =
    state.pools.find((p) => p.name.toLowerCase().includes("iso"))?.name ||
    state.pools[0]?.name ||
    "default";

  const topToolsHtml = `
    <div class="two-col" style="margin-bottom:18px;">
      <div class="card">
        <div class="card-header">
          <div class="card-title">⬆️ Upload File ISO Langsung dari Browser</div>
          <span class="small muted">.iso (Streaming upload)</span>
        </div>
        <form id="form-upload-iso" class="upload-box">
          <div class="form-grid">
            <div class="form-group">
              <label>Target Storage Pool</label>
              <select name="pool" id="iso-upload-pool" ${state.pools.length ? "" : "disabled"}>
                ${
                  state.pools.length
                    ? state.pools
                        .map(
                          (p) =>
                            `<option value="${esc(p.name)}" ${p.name === defaultIsoPool ? "selected" : ""}>${esc(p.name)} (${esc(p.path)})</option>`
                        )
                        .join("")
                    : `<option value="">Belum ada pool</option>`
                }
              </select>
            </div>
            <div class="form-group">
              <label>Pilih File ISO (.iso)</label>
              <input type="file" name="file" id="iso-upload-file" accept=".iso" required ${state.pools.length ? "" : "disabled"} />
            </div>
          </div>
          <div id="iso-upload-progress-wrap" class="hidden" style="margin-top:12px;">
            <div class="mini-metric">
              <span id="iso-upload-status-text">Mengunggah...</span>
              <span id="iso-upload-pct">0%</span>
            </div>
            <div class="progress-bar"><div class="progress-fill" id="iso-upload-bar" style="width:0%"></div></div>
          </div>
          <div style="margin-top:14px;">
            <button type="submit" class="btn btn-primary" id="btn-upload-iso" ${state.pools.length ? "" : "disabled"}>Mulai Upload ISO</button>
          </div>
        </form>
      </div>

      <div class="card">
        <div class="card-header">
          <div class="card-title">➕ Buat Storage Pool Baru</div>
        </div>
        <form id="form-create-pool">
          <div class="form-group" style="margin-bottom:10px;">
            <label>Nama Pool *</label>
            <input type="text" name="name" required pattern="[a-zA-Z0-9._-]+" placeholder="misal: iso-images atau data-ssd" />
          </div>
          <div class="form-group" style="margin-bottom:10px;">
            <label>Direktori Host *</label>
            <input type="text" name="path" required placeholder="/var/lib/libvirt/iso" />
          </div>
          <div class="checkbox-row" style="margin-top:6px;margin-bottom:12px;">
            <label class="checkbox-label"><input type="checkbox" name="autostart" checked /> Autostart saat boot</label>
          </div>
          <button type="submit" class="btn btn-primary btn-block">+ Buat &amp; Aktifkan Pool</button>
        </form>
      </div>
    </div>
  `;

  const poolsHtml = state.pools.length
    ? state.pools
        .map((pool) => {
          const usedPct = pool.capacity_gb ? Math.round((pool.allocation_gb / pool.capacity_gb) * 100) : 0;
          return `
      <div class="card" style="margin-bottom:18px;">
        <div class="card-header">
          <div>
            <div class="card-title">${esc(pool.name)} <span class="badge ${pool.state === "active" ? "badge-running" : "badge-shutoff"}">${pool.state}</span></div>
            <div class="small mono muted">${esc(pool.path)}</div>
          </div>
          <div class="actions-row">
            <button class="btn btn-ghost btn-sm" data-pool-act="refresh" data-pool-name="${esc(pool.name)}">↻ Refresh</button>
            <button class="btn btn-ghost btn-sm" data-pool-act="${pool.state === "active" ? "stop" : "start"}" data-pool-name="${esc(pool.name)}">${pool.state === "active" ? "Stop" : "Start"}</button>
            <button class="btn btn-primary btn-sm" data-new-vol="${esc(pool.name)}" ${pool.state === "active" ? "" : "disabled"}>+ Buat Volume Baru</button>
            <button class="btn btn-danger btn-sm" data-pool-del="${esc(pool.name)}">Hapus Pool</button>
          </div>
        </div>
        <div class="small muted">Terpakai ${pool.allocation_gb} GB dari ${pool.capacity_gb} GB (Tersedia ${pool.available_gb} GB)</div>
        <div class="progress-bar" style="margin-bottom:16px;"><div class="progress-fill disk" style="width:${Math.min(100, usedPct)}%"></div></div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Nama Volume</th>
                <th>Format</th>
                <th>Kapasitas</th>
                <th>Alokasi</th>
                <th>Path</th>
                <th>Aksi</th>
              </tr>
            </thead>
            <tbody>
              ${
                pool.volumes.length
                  ? pool.volumes
                      .map(
                        (v) => `
                  <tr>
                    <td><strong>${esc(v.name)}</strong></td>
                    <td class="mono">${esc(v.format)}</td>
                    <td>${v.capacity_gb} GB</td>
                    <td>${v.allocation_gb} GB</td>
                    <td class="mono small muted">${esc(v.path)}</td>
                    <td><button class="btn btn-danger btn-sm" data-del-vol="${esc(v.name)}" data-del-pool="${esc(pool.name)}">Hapus</button></td>
                  </tr>`
                      )
                      .join("")
                  : `<tr><td colspan="6" class="muted">Tidak ada volume di pool ini.</td></tr>`
              }
            </tbody>
          </table>
        </div>
      </div>`;
        })
        .join("")
    : `
      <div class="card" style="text-align:center;padding:28px;">
        <div class="card-title" style="margin-bottom:8px;">Belum ada Storage Pool yang didefinisikan di libvirt</div>
        <div class="small muted" style="margin-bottom:16px;">Klik tombol di bawah untuk membuat pool standar <code>default</code> di <code>/var/lib/libvirt/images</code>.</div>
        <button class="btn btn-primary" id="btn-init-default-pool">+ Buat Pool 'default' (/var/lib/libvirt/images)</button>
      </div>`;

  $("#main-content").innerHTML = topToolsHtml + poolsHtml;

  $("#btn-init-default-pool")?.addEventListener("click", async () => {
    try {
      await api.createPool({ name: "default", path: "/var/lib/libvirt/images", autostart: true });
      toast("Storage pool 'default' berhasil dibuat dan diaktifkan", "success");
      await refreshGlobalData();
      renderStoragePools();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("#form-create-pool")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      await api.createPool({
        name: String(fd.get("name")).trim(),
        path: String(fd.get("path")).trim(),
        autostart: fd.get("autostart") === "on",
      });
      toast("Storage pool baru berhasil dibuat", "success");
      await refreshGlobalData();
      renderStoragePools();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $$("[data-pool-act]").forEach((btn) =>
    btn.addEventListener("click", async () => {
      try {
        await api.poolAction(btn.dataset.poolName, btn.dataset.poolAct);
        toast(`Pool '${btn.dataset.poolName}' diperbarui`, "success");
        await refreshGlobalData();
        renderStoragePools();
      } catch (err) {
        toast(err.message, "error");
      }
    })
  );

  $$("[data-pool-del]").forEach((btn) =>
    btn.addEventListener("click", async () => {
      const pname = btn.dataset.poolDel;
      if (!window.confirm(`Hapus definisi Storage Pool '${pname}'? (File disk di direktori tidak dihapus)`)) return;
      try {
        await api.deletePool(pname);
        toast(`Pool '${pname}' dihapus`, "success");
        await refreshGlobalData();
        renderStoragePools();
      } catch (err) {
        toast(err.message, "error");
      }
    })
  );

  $("#form-upload-iso")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const poolName = $("#iso-upload-pool").value;
    const fileInput = $("#iso-upload-file");
    const file = fileInput.files?.[0];
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".iso")) {
      toast("File harus berekstensi .iso", "error");
      return;
    }

    const btn = $("#btn-upload-iso");
    const progWrap = $("#iso-upload-progress-wrap");
    const bar = $("#iso-upload-bar");
    const pctEl = $("#iso-upload-pct");
    const txtEl = $("#iso-upload-status-text");

    btn.disabled = true;
    progWrap.classList.remove("hidden");
    bar.style.width = "0%";
    pctEl.textContent = "0%";
    txtEl.textContent = `Mengunggah ${file.name}...`;

    try {
      const res = await api.uploadIso(poolName, file, (pct, loaded, total) => {
        bar.style.width = `${pct}%`;
        pctEl.textContent = `${pct}%`;
        const mbLoaded = (loaded / (1024 * 1024)).toFixed(1);
        const mbTotal = (total / (1024 * 1024)).toFixed(1);
        txtEl.textContent = `Mengunggah ${file.name} (${mbLoaded} / ${mbTotal} MB)`;
      });
      toast(`ISO '${res.filename}' berhasil diunggah ke pool '${res.pool}'`, "success");
      await refreshGlobalData();
      renderStoragePools();
    } catch (err) {
      toast(err.message, "error");
      btn.disabled = false;
    }
  });

  $$("[data-new-vol]").forEach((btn) =>
    btn.addEventListener("click", async () => {
      const poolName = btn.dataset.newVol;
      const name = window.prompt(`Nama volume baru di pool '${poolName}' (misal: data-disk):`);
      if (!name) return;
      const sizeStr = window.prompt("Ukuran volume (GB):", "20");
      if (!sizeStr) return;
      try {
        await api.createVolume(poolName, { name: name.trim(), size_gb: Number(sizeStr), format: "qcow2" });
        toast(`Volume '${name}' berhasil dibuat`, "success");
        await refreshGlobalData();
        renderStoragePools();
      } catch (err) {
        toast(err.message, "error");
      }
    })
  );

  $$("[data-del-vol]").forEach((btn) =>
    btn.addEventListener("click", async () => {
      const poolName = btn.dataset.delPool;
      const volName = btn.dataset.delVol;
      if (!window.confirm(`Hapus volume '${volName}' dari pool '${poolName}'?`)) return;
      try {
        await api.deleteVolume(poolName, volName);
        toast(`Volume '${volName}' dihapus`, "success");
        await refreshGlobalData();
        renderStoragePools();
      } catch (err) {
        toast(err.message, "error");
      }
    })
  );
}

// ---------------- Virtual Networks View ----------------
function renderNetworks() {
  $("#main-content").innerHTML = `
    <div class="two-col">
      <div class="card">
        <div class="card-header">
          <div class="card-title">Daftar Virtual Networks</div>
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Nama</th>
                <th>Status</th>
                <th>Bridge</th>
                <th>Mode</th>
                <th>Subnet / DHCP</th>
                <th>Aksi</th>
              </tr>
            </thead>
            <tbody>
              ${state.networks
                .map(
                  (n) => `
                <tr>
                  <td><strong>${esc(n.name)}</strong></td>
                  <td><span class="badge ${n.active ? "badge-running" : "badge-shutoff"}">${n.active ? "Active" : "Inactive"}</span></td>
                  <td class="mono">${esc(n.bridge || "-")}</td>
                  <td>${esc(n.forward_mode)}</td>
                  <td class="mono small">
                    ${esc(n.subnet || "-")}
                    ${n.dhcp_start ? `<div class="muted">DHCP: ${esc(n.dhcp_start)} - ${esc(n.dhcp_end)}</div>` : ""}
                  </td>
                  <td>
                    <div class="actions-row">
                      <button class="btn btn-ghost btn-sm" data-net-act="${n.active ? "stop" : "start"}" data-net-name="${esc(n.name)}">${n.active ? "Stop" : "Start"}</button>
                      <button class="btn btn-danger btn-sm" data-net-del="${esc(n.name)}">Hapus</button>
                    </div>
                  </td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <div class="card-title">Buat Virtual Network Baru</div>
        </div>
        <form id="form-create-net">
          <div class="form-group" style="margin-bottom:10px;">
            <label>Nama Network</label>
            <input type="text" name="name" required pattern="[a-zA-Z0-9._-]+" placeholder="misal: internal-lan" />
          </div>
          <div class="inline-2" style="margin-bottom:10px;">
            <div class="form-group">
              <label>Nama Bridge</label>
              <input type="text" name="bridge" value="virbr2" required />
            </div>
            <div class="form-group">
              <label>Forward Mode</label>
              <select name="forward_mode">
                <option value="nat" selected>NAT</option>
                <option value="route">Routed</option>
                <option value="isolated">Isolated</option>
              </select>
            </div>
          </div>
          <div class="inline-2" style="margin-bottom:10px;">
            <div class="form-group">
              <label>Gateway IP</label>
              <input type="text" name="ip_address" value="192.168.150.1" required />
            </div>
            <div class="form-group">
              <label>Netmask</label>
              <input type="text" name="netmask" value="255.255.255.0" required />
            </div>
          </div>
          <div class="inline-2" style="margin-bottom:10px;">
            <div class="form-group">
              <label>DHCP Start</label>
              <input type="text" name="dhcp_start" value="192.168.150.10" />
            </div>
            <div class="form-group">
              <label>DHCP End</label>
              <input type="text" name="dhcp_end" value="192.168.150.254" />
            </div>
          </div>
          <div class="checkbox-row" style="margin-bottom:14px;">
            <label class="checkbox-label"><input type="checkbox" name="dhcp_enabled" checked /> Aktifkan DHCP</label>
            <label class="checkbox-label"><input type="checkbox" name="autostart" checked /> Autostart</label>
          </div>
          <button type="submit" class="btn btn-primary btn-block">+ Buat Virtual Network</button>
        </form>
      </div>
    </div>
  `;

  $("#form-create-net").onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      await api.createNetwork({
        name: fd.get("name"),
        bridge: fd.get("bridge"),
        forward_mode: fd.get("forward_mode"),
        ip_address: fd.get("ip_address"),
        netmask: fd.get("netmask"),
        dhcp_enabled: fd.get("dhcp_enabled") === "on",
        dhcp_start: fd.get("dhcp_start"),
        dhcp_end: fd.get("dhcp_end"),
        autostart: fd.get("autostart") === "on",
      });
      toast("Virtual Network berhasil dibuat", "success");
      await refreshGlobalData();
      renderNetworks();
    } catch (err) {
      toast(err.message, "error");
    }
  };

  $$("[data-net-act]").forEach((btn) =>
    btn.addEventListener("click", async () => {
      try {
        await api.networkAction(btn.dataset.netName, btn.dataset.netAct);
        toast(`Network '${btn.dataset.netName}' diperbarui`, "success");
        await refreshGlobalData();
        renderNetworks();
      } catch (err) {
        toast(err.message, "error");
      }
    })
  );

  $$("[data-net-del]").forEach((btn) =>
    btn.addEventListener("click", async () => {
      const name = btn.dataset.netDel;
      if (!window.confirm(`Hapus Virtual Network '${name}'?`)) return;
      try {
        await api.deleteNetwork(name);
        toast(`Network '${name}' dihapus`, "success");
        await refreshGlobalData();
        renderNetworks();
      } catch (err) {
        toast(err.message, "error");
      }
    })
  );
}

// ---------------- Cluster View ----------------
async function renderClusterView() {
  $("#main-content").innerHTML = `<div class="loading-box">Memuat status cluster...</div>`;
  let cl;
  try {
    cl = await api.getClusterStatus();
  } catch (err) {
    $("#main-content").innerHTML = `<div class="card">${esc(err.message)}</div>`;
    return;
  }

  const defaultUrl = window.location.origin;
  const defaultHost = (state.host?.hostname || "halubox-node-01").split(" ")[0];
  const isAdmin = state.user?.role === "admin";

  if (!cl.enabled) {
    $("#main-content").innerHTML = `
      <div class="card" style="margin-bottom:18px;">
        <div class="card-header" style="margin-bottom:6px;">
          <div class="card-title">Status Node: <span class="badge badge-shutoff">Standalone</span></div>
        </div>
        <div class="small muted">
          Node ini belum tergabung dalam cluster. Anda dapat <strong>membuat cluster baru</strong> sebagai Primary Node, atau <strong>bergabung (Join)</strong> ke cluster HaluBox lain menggunakan Join Token.
        </div>
      </div>

      <div class="two-col">
        <div class="card">
          <div class="card-header">
            <div class="card-title">➕ Buat Cluster Baru (Primary Node)</div>
          </div>
          <form id="form-cluster-create">
            <div class="form-group" style="margin-bottom:10px;">
              <label>Nama Cluster *</label>
              <input type="text" name="cluster_name" required pattern="[a-zA-Z0-9._-]+" value="halubox-cluster" placeholder="misal: homelab-prod" />
            </div>
            <div class="form-group" style="margin-bottom:10px;">
              <label>Nama Node Lokal *</label>
              <input type="text" name="node_name" required value="${esc(defaultHost)}" placeholder="node-01" />
            </div>
            <div class="form-group" style="margin-bottom:10px;">
              <label>URL Akses Node Ini *</label>
              <input type="text" name="advertise_url" required value="${esc(defaultUrl)}" placeholder="http://192.168.1.10:8000" />
            </div>
            <div class="form-group" style="margin-bottom:14px;">
              <label>IP / Host SSH (Opsional, untuk migrasi VM)</label>
              <input type="text" name="ssh_host" placeholder="192.168.1.10" />
            </div>
            <button type="submit" class="btn btn-primary btn-block" ${isAdmin ? "" : "disabled"}>Buat Cluster Sekarang</button>
          </form>
        </div>

        <div class="card">
          <div class="card-header">
            <div class="card-title">🔗 Gabung ke Cluster (Join Worker Node)</div>
          </div>
          <form id="form-cluster-join">
            <div class="form-group" style="margin-bottom:10px;">
              <label>URL Primary Node *</label>
              <input type="text" name="primary_url" required placeholder="http://192.168.1.10:8000" />
            </div>
            <div class="form-group" style="margin-bottom:10px;">
              <label>Cluster Join Token *</label>
              <input type="text" name="join_token" required placeholder="hb-join-xxxxxxxxxxxxxxxx" />
            </div>
            <div class="form-group" style="margin-bottom:10px;">
              <label>Nama Node Lokal *</label>
              <input type="text" name="node_name" required value="${esc(defaultHost)}" placeholder="node-02" />
            </div>
            <div class="form-group" style="margin-bottom:14px;">
              <label>URL Akses Node Ini *</label>
              <input type="text" name="advertise_url" required value="${esc(defaultUrl)}" placeholder="http://192.168.1.11:8000" />
            </div>
            <button type="submit" class="btn btn-success btn-block" ${isAdmin ? "" : "disabled"}>Gabung ke Cluster</button>
          </form>
        </div>
      </div>
    `;

    $("#form-cluster-create").onsubmit = async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        await api.createCluster({
          cluster_name: String(fd.get("cluster_name")).trim(),
          node_name: String(fd.get("node_name")).trim(),
          advertise_url: String(fd.get("advertise_url")).trim(),
          ssh_host: String(fd.get("ssh_host") || "").trim() || null,
        });
        toast("Cluster HaluBox berhasil dibuat!", "success");
        await renderClusterView();
      } catch (err) {
        toast(err.message, "error");
      }
    };

    $("#form-cluster-join").onsubmit = async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        await api.joinCluster({
          primary_url: String(fd.get("primary_url")).trim(),
          join_token: String(fd.get("join_token")).trim(),
          node_name: String(fd.get("node_name")).trim(),
          advertise_url: String(fd.get("advertise_url")).trim(),
        });
        toast("Berhasil bergabung ke cluster!", "success");
        await renderClusterView();
      } catch (err) {
        toast(err.message, "error");
      }
    };
    return;
  }

  // Active Cluster View
  const ramPct = cl.total_memory_mb ? Math.round((cl.used_memory_mb / cl.total_memory_mb) * 100) : 0;
  const remoteNodes = cl.nodes.filter((n) => !n.is_local);

  $("#main-content").innerHTML = `
    <div class="stats-grid">
      <div class="card">
        <div class="stat-label">Cluster &amp; Nodes</div>
        <div class="stat-value">${cl.nodes_online} / ${cl.nodes_total}</div>
        <div class="stat-sub"><strong>${esc(cl.cluster_name)}</strong> • Role: ${esc(cl.role)}</div>
      </div>
      <div class="card">
        <div class="stat-label">Total CPU Cluster</div>
        <div class="stat-value">${cl.total_cpu_cores} Cores</div>
        <div class="stat-sub">Gabungan seluruh node online</div>
      </div>
      <div class="card">
        <div class="stat-label">Total Memori Cluster</div>
        <div class="stat-value">${fmtMb(cl.used_memory_mb)}</div>
        <div class="stat-sub">dari ${fmtMb(cl.total_memory_mb)} (${ramPct}%)</div>
        <div class="progress-bar"><div class="progress-fill ram" style="width:${Math.min(100, ramPct)}%"></div></div>
      </div>
      <div class="card">
        <div class="stat-label">Total VM Cluster</div>
        <div class="stat-value">${cl.running_vms} / ${cl.total_vms}</div>
        <div class="stat-sub">Running di seluruh node online</div>
      </div>
    </div>

    ${
      isAdmin
        ? `
      <div class="card" style="margin-bottom:18px;">
        <div class="card-header">
          <div class="card-title">🔑 Informasi Join Cluster (Untuk Menambahkan Node Baru)</div>
          <div class="actions-row">
            <button class="btn btn-ghost btn-sm" id="btn-cluster-rotate">↻ Putar Token</button>
            <button class="btn btn-danger btn-sm" id="btn-cluster-leave">Keluar / Bubarkan Cluster</button>
          </div>
        </div>
        <div class="form-grid">
          <div class="form-group">
            <label>Primary Node URL</label>
            <input type="text" readonly value="${esc(cl.primary_url || defaultUrl)}" class="mono" onclick="this.select()" />
          </div>
          <div class="form-group">
            <label>Cluster Join Token</label>
            <div style="display:flex;gap:8px;">
              <input type="text" readonly id="cluster-join-token-input" value="${esc(cl.join_token || "")}" class="mono" onclick="this.select()" />
              <button class="btn btn-primary btn-sm" id="btn-copy-join-token">Salin</button>
            </div>
          </div>
        </div>
      </div>`
        : ""
    }

    <div class="card" style="margin-bottom:18px;">
      <div class="card-header">
        <div class="card-title">Daftar Node Cluster (${cl.nodes.length})</div>
        <button class="btn btn-ghost btn-sm" id="btn-cluster-refresh">↻ Cek Status Node</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Node</th>
              <th>Role</th>
              <th>Status</th>
              <th>URL / SSH</th>
              <th>CPU</th>
              <th>Memori</th>
              <th>VM</th>
              <th>Aksi</th>
            </tr>
          </thead>
          <tbody>
            ${cl.nodes
              .map(
                (n) => `
              <tr>
                <td>
                  <strong>${esc(n.name)}</strong>
                  ${n.is_local ? `<span class="badge badge-running" style="margin-left:6px;">Lokal</span>` : ""}
                  <div class="small muted">${esc(n.hypervisor || "-")}</div>
                </td>
                <td><span class="badge ${n.role === "primary" ? "badge-paused" : "badge-muted"}">${esc(n.role)}</span></td>
                <td>
                  <span class="badge ${n.status === "online" ? "badge-running" : "badge-danger"}">${n.status.toUpperCase()}</span>
                  ${n.error ? `<div class="small" style="color:#f87171;max-width:180px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${esc(n.error)}">${esc(n.error)}</div>` : ""}
                </td>
                <td class="mono small">
                  <a href="${esc(n.url)}" target="_blank" style="color:#93c5fd;text-decoration:none;">${esc(n.url)}</a>
                  <div class="muted">SSH: ${esc(n.ssh_host || "-")}</div>
                </td>
                <td>${n.status === "online" ? `${n.cpu_usage_pct}% (${n.cpu_cores}c)` : "-"}</td>
                <td>${n.status === "online" ? `${fmtMb(n.memory_used_mb)} / ${fmtMb(n.memory_total_mb)}` : "-"}</td>
                <td>${n.status === "online" ? `${n.vms_running} / ${n.vms_total}` : "-"}</td>
                <td>
                  <div class="actions-row">
                    ${!n.is_local ? `<a href="${esc(n.url)}" target="_blank" class="btn btn-ghost btn-sm">Buka ↗</a>` : ""}
                    ${isAdmin && !n.is_local ? `<button class="btn btn-danger btn-sm" data-node-remove="${esc(n.node_id)}">Hapus</button>` : ""}
                  </div>
                </td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>
    </div>

    <div class="two-col">
      <div class="card">
        <div class="card-header">
          <div class="card-title">➕ Tambah Node Manual</div>
          ${state.host?.mode === "demo" && isAdmin ? `<button class="btn btn-ghost btn-sm" id="btn-add-sim-node">+ Node Simulasi</button>` : ""}
        </div>
        <form id="form-cluster-add-node">
          <div class="form-group" style="margin-bottom:10px;">
            <label>Nama Node *</label>
            <input type="text" name="name" required placeholder="halubox-node-02" />
          </div>
          <div class="form-group" style="margin-bottom:10px;">
            <label>URL HaluBox Node *</label>
            <input type="text" name="url" required placeholder="http://192.168.1.11:8000" />
          </div>
          <div class="form-group" style="margin-bottom:14px;">
            <label>IP / Host SSH (Untuk Migrasi VM)</label>
            <input type="text" name="ssh_host" placeholder="192.168.1.11" />
          </div>
          <button type="submit" class="btn btn-primary btn-block" ${isAdmin ? "" : "disabled"}>+ Tambah ke Cluster</button>
        </form>
      </div>

      <div class="card">
        <div class="card-header">
          <div class="card-title">🚚 Migrasi VM ke Node Lain</div>
        </div>
        <form id="form-cluster-migrate">
          <div class="form-group" style="margin-bottom:10px;">
            <label>Pilih VM Lokal</label>
            <select name="vm_name" required ${state.vms.length ? "" : "disabled"}>
              ${
                state.vms.length
                  ? state.vms.map((v) => `<option value="${esc(v.name)}">${esc(v.name)} (${v.state})</option>`).join("")
                  : `<option value="">Tidak ada VM lokal</option>`
              }
            </select>
          </div>
          <div class="form-group" style="margin-bottom:10px;">
            <label>Node Tujuan</label>
            <select name="target_node_id" required ${remoteNodes.length ? "" : "disabled"}>
              ${
                remoteNodes.length
                  ? remoteNodes.map((n) => `<option value="${esc(n.node_id)}">${esc(n.name)} (${esc(n.ssh_host || n.url)})</option>`).join("")
                  : `<option value="">Tambahkan node lain terlebih dahulu</option>`
              }
            </select>
          </div>
          <div class="form-group" style="margin-bottom:10px;">
            <label>SSH User (Libvirt qemu+ssh)</label>
            <input type="text" name="ssh_user" value="root" required />
          </div>
          <div class="checkbox-row" style="margin-bottom:14px;">
            <label class="checkbox-label"><input type="checkbox" name="live" checked /> Live Migration (Tanpa mati)</label>
            <label class="checkbox-label"><input type="checkbox" name="copy_storage" /> Copy Storage (Non-shared disk)</label>
          </div>
          <button type="submit" class="btn btn-warning btn-block" ${remoteNodes.length && state.vms.length ? "" : "disabled"}>🚚 Mulai Migrasi VM</button>
        </form>
      </div>
    </div>
  `;

  $("#btn-cluster-refresh")?.addEventListener("click", renderClusterView);

  $("#btn-copy-join-token")?.addEventListener("click", async () => {
    const val = $("#cluster-join-token-input")?.value || "";
    try {
      await navigator.clipboard.writeText(val);
      toast("Join Token berhasil disalin", "success");
    } catch {
      toast("Silakan salin token secara manual", "info");
    }
  });

  $("#btn-cluster-rotate")?.addEventListener("click", async () => {
    if (!window.confirm("Putar (regenerate) Cluster Join Token? Token lama tidak akan berlaku lagi.")) return;
    try {
      await api.rotateClusterToken();
      toast("Cluster Join Token diperbarui", "success");
      await renderClusterView();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("#btn-cluster-leave")?.addEventListener("click", async () => {
    if (!window.confirm(`Keluar / bubarkan cluster '${cl.cluster_name}' dari node ini?`)) return;
    try {
      await api.leaveCluster();
      toast("Node telah keluar dari cluster", "success");
      await renderClusterView();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $$("[data-node-remove]").forEach((btn) =>
    btn.addEventListener("click", async () => {
      const nid = btn.dataset.nodeRemove;
      if (!window.confirm("Hapus node ini dari daftar cluster?")) return;
      try {
        await api.removeClusterNode(nid);
        toast("Node dihapus dari cluster", "success");
        await renderClusterView();
      } catch (err) {
        toast(err.message, "error");
      }
    })
  );

  $("#btn-add-sim-node")?.addEventListener("click", async () => {
    const idx = cl.nodes.length + 1;
    try {
      await api.addClusterNode({
        name: `halubox-worker-0${idx}`,
        url: `http://192.168.122.${10 + idx}:8000`,
        ssh_host: `192.168.122.${10 + idx}`,
        role: "worker",
        simulated: true,
      });
      toast(`Node simulasi halubox-worker-0${idx} ditambahkan`, "success");
      await renderClusterView();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("#form-cluster-add-node")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      await api.addClusterNode({
        name: String(fd.get("name")).trim(),
        url: String(fd.get("url")).trim(),
        ssh_host: String(fd.get("ssh_host") || "").trim() || null,
        role: "worker",
        simulated: false,
      });
      toast("Node berhasil ditambahkan ke cluster", "success");
      await renderClusterView();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("#form-cluster-migrate")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const vmName = String(fd.get("vm_name"));
    if (!window.confirm(`Mulai migrasi VM '${vmName}' ke node tujuan?`)) return;
    try {
      const res = await api.migrateVm({
        vm_name: vmName,
        target_node_id: String(fd.get("target_node_id")),
        ssh_user: String(fd.get("ssh_user") || "root").trim(),
        live: fd.get("live") === "on",
        copy_storage: fd.get("copy_storage") === "on",
      });
      toast(res.message || "Migrasi VM berhasil!", "success");
      await refreshGlobalData();
      await renderClusterView();
    } catch (err) {
      toast(err.message, "error");
    }
  });
}

// ---------------- Users Management View (Admin Only) ----------------
async function renderUsersView() {
  if (state.user?.role !== "admin") {
    $("#main-content").innerHTML = `<div class="card">Halaman ini khusus untuk Administrator.</div>`;
    return;
  }
  $("#main-content").innerHTML = `<div class="loading-box">Memuat daftar user...</div>`;
  let users = [];
  try {
    users = await api.listUsers();
  } catch (err) {
    $("#main-content").innerHTML = `<div class="card">${esc(err.message)}</div>`;
    return;
  }

  $("#main-content").innerHTML = `
    <div class="two-col">
      <div class="card">
        <div class="card-header">
          <div class="card-title">Daftar Pengguna (${users.length})</div>
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Username</th>
                <th>Nama Lengkap</th>
                <th>Role</th>
                <th>Status</th>
                <th>Aksi</th>
              </tr>
            </thead>
            <tbody>
              ${users
                .map(
                  (u) => `
                <tr>
                  <td><strong>${esc(u.username)}</strong></td>
                  <td>${esc(u.full_name || "-")}</td>
                  <td><span class="badge ${u.role === "admin" ? "badge-running" : u.role === "operator" ? "badge-paused" : "badge-shutoff"}">${esc(u.role)}</span></td>
                  <td><span class="badge ${u.active ? "badge-running" : "badge-danger"}">${u.active ? "Aktif" : "Nonaktif"}</span></td>
                  <td>
                    <div class="actions-row">
                      <button class="btn btn-ghost btn-sm" data-user-role="${esc(u.username)}" data-cur-role="${esc(u.role)}">Ubah Role</button>
                      <button class="btn btn-ghost btn-sm" data-user-resetpw="${esc(u.username)}">Reset PW</button>
                      <button class="btn btn-danger btn-sm" data-user-del="${esc(u.username)}" ${u.username === state.user.username ? "disabled" : ""}>Hapus</button>
                    </div>
                  </td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <div class="card-title">Tambah User Baru</div>
        </div>
        <form id="form-create-user">
          <div class="form-group" style="margin-bottom:10px;">
            <label>Username *</label>
            <input type="text" name="username" required pattern="[a-zA-Z0-9._-]+" minlength="3" placeholder="misal: ops-budi" />
          </div>
          <div class="form-group" style="margin-bottom:10px;">
            <label>Nama Lengkap</label>
            <input type="text" name="full_name" placeholder="Budi Santoso" />
          </div>
          <div class="form-group" style="margin-bottom:10px;">
            <label>Password * (min. 6 karakter)</label>
            <input type="password" name="password" required minlength="6" />
          </div>
          <div class="form-group" style="margin-bottom:14px;">
            <label>Role Hak Akses</label>
            <select name="role">
              <option value="operator" selected>operator (Kelola VM, Console, Snapshot, ISO)</option>
              <option value="viewer">viewer (Hanya Baca &amp; Monitoring)</option>
              <option value="admin">admin (Akses Penuh + Manajemen User)</option>
            </select>
          </div>
          <button type="submit" class="btn btn-primary btn-block">+ Tambah User</button>
        </form>
      </div>
    </div>
  `;

  $("#form-create-user").onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      await api.createUser({
        username: String(fd.get("username")).trim(),
        full_name: String(fd.get("full_name") || "").trim(),
        password: String(fd.get("password")),
        role: fd.get("role"),
      });
      toast("User baru berhasil ditambahkan", "success");
      await renderUsersView();
    } catch (err) {
      toast(err.message, "error");
    }
  };

  $$("[data-user-role]").forEach((btn) =>
    btn.addEventListener("click", async () => {
      const uname = btn.dataset.userRole;
      const cur = btn.dataset.curRole;
      const next = window.prompt(`Masukkan role baru untuk '${uname}' (admin / operator / viewer):`, cur);
      if (!next || !["admin", "operator", "viewer"].includes(next.trim())) return;
      try {
        await api.updateUser(uname, { role: next.trim() });
        toast(`Role '${uname}' diubah ke ${next.trim()}`, "success");
        await renderUsersView();
      } catch (err) {
        toast(err.message, "error");
      }
    })
  );

  $$("[data-user-resetpw]").forEach((btn) =>
    btn.addEventListener("click", async () => {
      const uname = btn.dataset.userResetpw;
      const pw = window.prompt(`Masukkan password baru untuk '${uname}' (min. 6 karakter):`);
      if (!pw) return;
      try {
        await api.updateUser(uname, { password: pw });
        toast(`Password '${uname}' berhasil direset`, "success");
      } catch (err) {
        toast(err.message, "error");
      }
    })
  );

  $$("[data-user-del]").forEach((btn) =>
    btn.addEventListener("click", async () => {
      const uname = btn.dataset.userDel;
      if (!window.confirm(`Hapus user '${uname}'?`)) return;
      try {
        await api.deleteUser(uname);
        toast(`User '${uname}' dihapus`, "success");
        await renderUsersView();
      } catch (err) {
        toast(err.message, "error");
      }
    })
  );
}

// ---------------- About View ----------------
function renderAboutView() {
  const h = state.host;
  $("#main-content").innerHTML = `
    <div class="card" style="margin-bottom:18px;text-align:center;padding:28px 20px;">
      <img src="/static/img/halubox-logo.png" alt="HaluBox KVM Manager" style="max-width:260px;width:100%;height:auto;margin-bottom:10px;" />
      <div style="font-size:16px;font-weight:700;margin-bottom:4px;">Simple KVM Web-Based Manager</div>
      <div class="small muted">Versi 1.1.0 • Lisensi Open Source MIT</div>
      <p class="small muted" style="max-width:680px;margin:14px auto 0;line-height:1.65;">
        <strong>HaluBox</strong> adalah aplikasi GUI berbasis web yang ringan dan praktis untuk mengelola mesin virtual
        <strong>KVM/QEMU (libvirt)</strong> langsung dari browser—tanpa perlu konfigurasi terminal yang rumit dan tanpa
        harus menginstall ulang sistem operasi Linux Anda.
      </p>
    </div>

    <div class="two-col" style="margin-bottom:18px;">
      <div class="card">
        <div class="card-header">
          <div class="card-title">✨ Fitur Utama</div>
        </div>
        <ul style="padding-left:18px;font-size:13.5px;color:var(--text-muted);display:flex;flex-direction:column;gap:7px;">
          <li><strong style="color:var(--text);">Web Console Terintegrasi</strong>: VNC grafis (noVNC) &amp; Serial TTY via WebSocket tanpa daemon websockify terpisah.</li>
          <li><strong style="color:var(--text);">Pengaturan Hardware Lengkap</strong>: CPU, Memori, Penyimpanan (Disk, ISO, Storage Pool), Jaringan (NAT/Bridge), dan XML.</li>
          <li><strong style="color:var(--text);">Preset OS Siap Pakai</strong>: Linux, Windows 10/11 (UEFI, Secure Boot, TPM 2.0, Hyper-V), serta OS X x86_64 &amp; ARM64 (QEMU TCG tanpa KVM).</li>
          <li><strong style="color:var(--text);">Import .ova &amp; Upload ISO</strong>: Konversi otomatis VMDK/VHD ke QCOW2 serta upload ISO langsung dari browser.</li>
          <li><strong style="color:var(--text);">Snapshot &amp; Cluster Multi-Node</strong>: Snapshot VM, manajemen cluster dengan Join Token, dan migrasi VM antar node.</li>
          <li><strong style="color:var(--text);">Keamanan JWT</strong>: Login token JWT dengan peran Admin, Operator, dan Viewer.</li>
        </ul>
      </div>

      <div class="card">
        <div class="card-header">
          <div class="card-title">📬 Pengembang &amp; Kontak</div>
        </div>
        <div style="display:flex;flex-direction:column;gap:12px;font-size:13.5px;">
          <div>
            <div class="small muted">Website Resmi</div>
            <a href="https://planetkode.com" target="_blank" rel="noopener noreferrer" style="color:#93c5fd;font-weight:600;text-decoration:none;font-size:15px;">
              🌐 https://planetkode.com
            </a>
          </div>
          <div>
            <div class="small muted">Email Kontak &amp; Dukungan</div>
            <a href="mailto:wagungs@gmail.com" style="color:#93c5fd;font-weight:600;text-decoration:none;font-size:15px;">
              ✉️ wagungs@gmail.com
            </a>
          </div>
          <div style="border-top:1px solid var(--border);padding-top:12px;">
            <div class="small muted" style="margin-bottom:6px;">Informasi Lingkungan Saat Ini</div>
            <div class="small">Host: <strong class="mono">${esc(h?.hostname || "-")}</strong></div>
            <div class="small">Hypervisor: <strong class="mono">${esc(h?.hypervisor || "-")}</strong></div>
            <div class="small">Mode: <strong class="mono">${esc(h?.mode || "-")}</strong></div>
            <div class="small">Stack: <span class="muted">Python FastAPI, Uvicorn, libvirt, QEMU/KVM, noVNC</span></div>
          </div>
        </div>
      </div>
    </div>
  `;
}

// ---------------- Auth UI Helpers ----------------
function showLoginOverlay(msg = "") {
  disconnectConsoles();
  if (state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
  state.user = null;
  $("#login-error").textContent = msg;
  $("#login-overlay").classList.remove("hidden");
}

function hideLoginOverlay() {
  $("#login-overlay").classList.add("hidden");
  $("#login-error").textContent = "";
}

function updateAuthChrome() {
  const u = state.user;
  if (!u) return;
  $("#topbar-user-chip").textContent = `👤 ${u.username} (${u.role})`;
  const usersNav = $("#nav-users-btn");
  if (u.role === "admin") usersNav.classList.remove("hidden");
  else usersNav.classList.add("hidden");
}

async function startAuthenticatedSession() {
  updateAuthChrome();
  hideLoginOverlay();
  await refreshGlobalData();
  await renderView();

  if (state.pollTimer) clearInterval(state.pollTimer);
  state.pollTimer = setInterval(async () => {
    if (!state.user) return;
    try {
      const [host, vms] = await Promise.all([api.getHost(), api.listVms()]);
      state.host = host;
      state.vms = vms;
      updateChrome();
    } catch {
      // silent
    }
  }, 5000);
}

// ---------------- Create VM Modal ----------------
function openCreateVmModal() {
  populateCreateVmOptions();
  $("#modal-create-vm").classList.remove("hidden");
}

function closeCreateVmModal() {
  $("#modal-create-vm").classList.add("hidden");
}

function openImportOvaModal() {
  populateCreateVmOptions();
  $("#ova-progress-wrap").classList.add("hidden");
  $("#btn-submit-import-ova").disabled = false;
  $("#modal-import-ova").classList.remove("hidden");
}

function closeImportOvaModal() {
  $("#modal-import-ova").classList.add("hidden");
}

// ---------------- Boot ----------------
function bindGlobalEvents() {
  $$(".nav-item").forEach((btn) =>
    btn.addEventListener("click", () => navigate(btn.dataset.view))
  );

  $("#btn-open-create-vm").addEventListener("click", openCreateVmModal);
  $("#btn-close-create-vm").addEventListener("click", closeCreateVmModal);
  $("#btn-cancel-create-vm").addEventListener("click", closeCreateVmModal);

  $("#btn-open-import-ova").addEventListener("click", openImportOvaModal);
  $("#btn-close-import-ova").addEventListener("click", closeImportOvaModal);
  $("#btn-cancel-import-ova").addEventListener("click", closeImportOvaModal);

  $("#form-import-ova").addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = e.target;
    const fileInput = $("#import-ova-file");
    const pathInput = $("#import-ova-path");
    const hasFile = fileInput.files && fileInput.files.length > 0;
    const hasPath = pathInput.value.trim().length > 0;

    if (!hasFile && !hasPath) {
      toast("Pilih file .ova untuk diunggah atau isi path file .ova di server", "error");
      return;
    }

    const fd = new FormData(form);
    if (!fd.get("vcpus")) fd.delete("vcpus");
    if (!fd.get("memory_mb")) fd.delete("memory_mb");
    fd.set("start_after_import", form.querySelector("input[name='start_after_import']").checked ? "true" : "false");

    const btn = $("#btn-submit-import-ova");
    const wrap = $("#ova-progress-wrap");
    const bar = $("#ova-progress-bar");
    const pctEl = $("#ova-progress-pct");
    const txtEl = $("#ova-progress-text");

    btn.disabled = true;
    wrap.classList.remove("hidden");
    bar.style.width = hasFile ? "0%" : "50%";
    pctEl.textContent = hasFile ? "0%" : "...";
    txtEl.textContent = hasFile
      ? `Mengunggah ${fileInput.files[0].name}...`
      : "Mengekstrak .ova & mengonversi disk ke qcow2 di server...";

    try {
      const vm = await api.importOva(fd, (pct, loaded, total) => {
        if (!hasFile) return;
        bar.style.width = `${pct}%`;
        pctEl.textContent = `${pct}%`;
        if (pct >= 100) {
          txtEl.textContent = "Upload selesai. Mengekstrak .ova & mengonversi disk VMDK → QCOW2 (mohon tunggu)...";
        } else {
          const mbL = (loaded / (1024 * 1024)).toFixed(1);
          const mbT = (total / (1024 * 1024)).toFixed(1);
          txtEl.textContent = `Mengunggah ${fileInput.files[0].name} (${mbL} / ${mbT} MB)`;
        }
      });
      closeImportOvaModal();
      form.reset();
      toast(`VM '${vm.name}' berhasil diimpor dari .ova!`, "success");
      await refreshGlobalData();
      await openVmDetail(vm.name, "console");
    } catch (err) {
      toast(err.message, "error");
      btn.disabled = false;
    }
  });

  // Auth: Login, Logout, Change Password
  $("#form-login").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const btn = $("#btn-login-submit");
    btn.disabled = true;
    $("#login-error").textContent = "";
    try {
      const res = await api.login(String(fd.get("username")), String(fd.get("password")));
      setToken(res.access_token);
      state.user = res.user;
      e.target.querySelector("input[name='password']").value = "";
      toast(`Selamat datang, ${res.user.full_name || res.user.username}!`, "success");
      await startAuthenticatedSession();
    } catch (err) {
      $("#login-error").textContent = err.message;
    } finally {
      btn.disabled = false;
    }
  });

  $("#btn-logout").addEventListener("click", () => {
    setToken("");
    showLoginOverlay("Anda telah keluar dari sesi.");
  });

  $("#btn-open-chgpass").addEventListener("click", () => {
    $("#modal-change-password").classList.remove("hidden");
  });
  $("#btn-close-chgpass").addEventListener("click", () => {
    $("#modal-change-password").classList.add("hidden");
  });
  $("#btn-cancel-chgpass").addEventListener("click", () => {
    $("#modal-change-password").classList.add("hidden");
  });
  $("#form-change-password").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    try {
      await api.changePassword(String(fd.get("old_password")), String(fd.get("new_password")));
      $("#modal-change-password").classList.add("hidden");
      e.target.reset();
      toast("Password berhasil diperbarui", "success");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("#btn-refresh-all").addEventListener("click", async () => {
    await refreshGlobalData();
    await renderView();
    toast("Data diperbarui", "info");
  });

  $("#create-vm-os-type")?.addEventListener("change", (e) => {
    const preset = e.target.value;
    if (preset === "windows11") {
      $("#create-vm-domain-type").value = "kvm";
      $("#create-vm-arch").value = "x86_64";
      $("#create-vm-os-hint").value = "Windows 11 Pro";
      $("#create-vm-vcpus").value = 4;
      $("#create-vm-ram").value = 4096;
      $("#create-vm-disk").value = 64;
      $("#create-vm-firmware").value = "uefi";
      $("#create-vm-video").value = "qxl";
      $("#create-vm-disk-bus").value = "sata";
      $("#create-vm-nic-model").value = "e1000e";
      $("#create-vm-hyperv").checked = true;
      $("#create-vm-tpm").checked = true;
      $("#create-vm-secboot").checked = true;
    } else if (preset === "windows10") {
      $("#create-vm-domain-type").value = "kvm";
      $("#create-vm-arch").value = "x86_64";
      $("#create-vm-os-hint").value = "Windows 10 / Server";
      $("#create-vm-vcpus").value = 4;
      $("#create-vm-ram").value = 4096;
      $("#create-vm-disk").value = 60;
      $("#create-vm-firmware").value = "uefi";
      $("#create-vm-video").value = "qxl";
      $("#create-vm-disk-bus").value = "sata";
      $("#create-vm-nic-model").value = "e1000e";
      $("#create-vm-hyperv").checked = true;
      $("#create-vm-tpm").checked = false;
      $("#create-vm-secboot").checked = false;
    } else if (preset === "osx_x86") {
      $("#create-vm-domain-type").value = "qemu";
      $("#create-vm-arch").value = "x86_64";
      $("#create-vm-os-hint").value = "OS X / macOS x86_64 (QEMU TCG)";
      $("#create-vm-vcpus").value = 4;
      $("#create-vm-ram").value = 4096;
      $("#create-vm-disk").value = 64;
      $("#create-vm-firmware").value = "uefi";
      $("#create-vm-video").value = "vga";
      $("#create-vm-disk-bus").value = "sata";
      $("#create-vm-nic-model").value = "e1000-82545em";
      $("#create-vm-hyperv").checked = false;
      $("#create-vm-tpm").checked = false;
      $("#create-vm-secboot").checked = false;
    } else if (preset === "osx_arm") {
      $("#create-vm-domain-type").value = "qemu";
      $("#create-vm-arch").value = "aarch64";
      $("#create-vm-os-hint").value = "OS X / macOS ARM64 (QEMU TCG)";
      $("#create-vm-vcpus").value = 4;
      $("#create-vm-ram").value = 4096;
      $("#create-vm-disk").value = 64;
      $("#create-vm-firmware").value = "uefi";
      $("#create-vm-video").value = "ramfb";
      $("#create-vm-disk-bus").value = "scsi";
      $("#create-vm-nic-model").value = "e1000e";
      $("#create-vm-hyperv").checked = false;
      $("#create-vm-tpm").checked = false;
      $("#create-vm-secboot").checked = false;
    } else {
      $("#create-vm-domain-type").value = "kvm";
      $("#create-vm-arch").value = "x86_64";
      $("#create-vm-os-hint").value = "Ubuntu 24.04 LTS";
      $("#create-vm-vcpus").value = 2;
      $("#create-vm-ram").value = 2048;
      $("#create-vm-disk").value = 20;
      $("#create-vm-firmware").value = "bios";
      $("#create-vm-video").value = "virtio";
      $("#create-vm-disk-bus").value = "virtio";
      $("#create-vm-nic-model").value = "virtio";
      $("#create-vm-hyperv").checked = false;
      $("#create-vm-tpm").checked = false;
      $("#create-vm-secboot").checked = false;
    }
  });

  $("#form-create-vm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const payload = {
      name: String(fd.get("name")).trim(),
      os_type: fd.get("os_type") || "linux",
      domain_type: fd.get("domain_type") || "kvm",
      arch: fd.get("arch") || "x86_64",
      os_hint: String(fd.get("os_hint") || "Linux"),
      vcpus: Number(fd.get("vcpus")),
      memory_mb: Number(fd.get("memory_mb")),
      cpu_mode: fd.get("cpu_mode"),
      firmware: fd.get("firmware") || "bios",
      video_model: fd.get("video_model") || "virtio",
      secure_boot: fd.get("secure_boot") === "on",
      enable_tpm: fd.get("enable_tpm") === "on",
      enable_hyperv: fd.get("enable_hyperv") === "on",
      storage_pool: fd.get("storage_pool") || "default",
      disk_size_gb: Number(fd.get("disk_size_gb")),
      disk_format: fd.get("disk_format"),
      disk_bus: fd.get("disk_bus"),
      iso_path: String(fd.get("iso_path") || "").trim() || null,
      virtio_iso_path: String(fd.get("virtio_iso_path") || "").trim() || null,
      opencore_image_path: String(fd.get("opencore_image_path") || "").trim() || null,
      network_type: fd.get("network_type"),
      network_source: String(fd.get("network_source") || "default").trim(),
      nic_model: fd.get("nic_model"),
      start_after_create: fd.get("start_after_create") === "on",
      autostart: fd.get("autostart") === "on",
    };

    try {
      const created = await api.createVm(payload);
      closeCreateVmModal();
      e.target.reset();
      toast(`VM '${created.name}' berhasil dibuat!`, "success");
      await refreshGlobalData();
      await openVmDetail(created.name, "console");
    } catch (err) {
      toast(err.message, "error");
    }
  });
}

async function init() {
  bindGlobalEvents();
  setUnauthorizedHandler(() => {
    showLoginOverlay("Sesi login Anda telah berakhir. Silakan masuk kembali.");
  });

  if (!getToken()) {
    showLoginOverlay();
    return;
  }

  try {
    state.user = await api.me();
    await startAuthenticatedSession();
  } catch {
    setToken("");
    showLoginOverlay();
  }
}

init();
