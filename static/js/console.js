import { getToken } from "./api.js";

let cachedRFB = null;

async function loadNoVncRFB() {
  if (cachedRFB) return cachedRFB;
  const sources = [
    "/static/vendor/novnc/core/rfb.js",
    "https://cdn.jsdelivr.net/npm/@novnc/novnc@1.5.0/lib/rfb.js",
  ];
  for (const src of sources) {
    try {
      const mod = await import(src);
      if (mod && mod.default) {
        cachedRFB = mod.default;
        return cachedRFB;
      }
    } catch {
      // try next source
    }
  }
  throw new Error(
    "Gagal memuat library noVNC. Jalankan install.sh untuk mengunduh noVNC secara lokal atau pastikan koneksi internet tersedia."
  );
}

export class VncConsoleController {
  constructor(containerEl, statusCallback) {
    this.containerEl = containerEl;
    this.onStatus = statusCallback || (() => {});
    this.rfb = null;
    this.scale = true;
    this.demoCleanup = null;
  }

  disconnect() {
    if (this.demoCleanup) {
      this.demoCleanup();
      this.demoCleanup = null;
    }
    if (this.rfb) {
      try {
        this.rfb.disconnect();
      } catch {
        // ignore
      }
      this.rfb = null;
    }
    this.containerEl.innerHTML = "";
    this.onStatus("Terputus", "shutoff");
  }

  async connect(vm, isDemoMode) {
    this.disconnect();
    if (vm.state !== "running") {
      this.containerEl.innerHTML = `<div class="console-placeholder">VM <b>${vm.name}</b> sedang mati (${vm.state}). Nyalakan VM terlebih dahulu untuk membuka Console VNC.</div>`;
      this.onStatus("VM Mati", "shutoff");
      return;
    }

    if (isDemoMode) {
      this._startDemoVncCanvas(vm);
      return;
    }

    this.onStatus("Menghubungkan VNC...", "paused");
    try {
      const RFB = await loadNoVncRFB();
      const proto = window.location.protocol === "https:" ? "wss" : "ws";
      const token = encodeURIComponent(getToken());
      const wsUrl = `${proto}://${window.location.host}/ws/vnc/${encodeURIComponent(vm.name)}?token=${token}`;

      this.containerEl.innerHTML = "";
      const rfb = new RFB(this.containerEl, wsUrl, {
        wsProtocols: ["binary"],
      });
      rfb.scaleViewport = this.scale;
      rfb.resizeSession = false;
      rfb.background = "#020617";

      rfb.addEventListener("connect", () => {
        this.onStatus(`Terhubung VNC (:${vm.graphics?.port || "auto"})`, "running");
      });
      rfb.addEventListener("disconnect", (e) => {
        const clean = e.detail?.clean;
        this.onStatus(clean ? "Terputus" : "Koneksi VNC terputus", "shutoff");
      });
      rfb.addEventListener("credentialsrequired", () => {
        const pass = window.prompt("Masukkan password VNC untuk VM ini:");
        if (pass !== null) rfb.sendCredentials({ password: pass });
      });

      this.rfb = rfb;
    } catch (err) {
      this.containerEl.innerHTML = `<div class="console-placeholder">${err.message}</div>`;
      this.onStatus("Gagal", "danger");
    }
  }

  sendCtrlAltDel() {
    if (this.rfb) {
      this.rfb.sendCtrlAltDel();
    } else if (this._demoTriggerReboot) {
      this._demoTriggerReboot();
    }
  }

  toggleScale() {
    this.scale = !this.scale;
    if (this.rfb) {
      this.rfb.scaleViewport = this.scale;
    }
    return this.scale;
  }

  takeScreenshot(vmName) {
    const canvas = this.containerEl.querySelector("canvas");
    if (!canvas) return false;
    const link = document.createElement("a");
    link.download = `${vmName}-console.png`;
    link.href = canvas.toDataURL("image/png");
    link.click();
    return true;
  }

  toggleFullscreen() {
    const target = this.containerEl.parentElement || this.containerEl;
    if (!document.fullscreenElement) {
      target.requestFullscreen?.();
    } else {
      document.exitFullscreen?.();
    }
  }

  _startDemoVncCanvas(vm) {
    this.containerEl.innerHTML = "";
    const canvas = document.createElement("canvas");
    canvas.width = 960;
    canvas.height = 540;
    canvas.tabIndex = 0;
    canvas.className = "demo-vnc-canvas";
    this.containerEl.appendChild(canvas);

    const ctx = canvas.getContext("2d");
    const lines = [
      `SeaBIOS (version 1.16.3-debian-1.16.3-2)`,
      `Booting from Hard Disk...`,
      `[    0.000000] Linux version 6.8.0-45-generic (KVM/QEMU x86_64)`,
      `[    0.412104] smpboot: Total of ${vm.cpu.vcpus} processors activated`,
      `[    0.684912] Memory: ${vm.memory.memory_mb} MiB available (virtio-balloon)`,
      `[    1.219402] virtio_net: enp1s0 link up (${vm.networks[0]?.ip_address || "DHCP"})`,
      `[    1.804119] systemd[1]: Reached target Multi-User System.`,
      ``,
      `${vm.os_hint} — ${vm.name} tty1`,
      `VNC Framebuffer Display (Demo Mode — klik layar & ketik perintah, misal: help, uname, free)`,
      ``,
    ];
    let currentInput = "";
    let cursorOn = true;

    const render = () => {
      ctx.fillStyle = "#040914";
      ctx.fillRect(0, 0, canvas.width, canvas.height);

      // Subtle top bar inside simulated framebuffer
      ctx.fillStyle = "#0f172a";
      ctx.fillRect(0, 0, canvas.width, 30);
      ctx.fillStyle = "#94a3b8";
      ctx.font = "13px monospace";
      ctx.fillText(`QEMU/KVM VGA — ${vm.name} (${vm.cpu.vcpus} vCPU, ${vm.memory.memory_mb} MiB RAM)  [VNC :${vm.graphics?.port || 5900}]`, 14, 20);

      ctx.font = "15px monospace";
      const visible = lines.slice(-22);
      let y = 58;
      for (const l of visible) {
        ctx.fillStyle = l.startsWith("[") ? "#38bdf8" : "#e2e8f0";
        ctx.fillText(l, 16, y);
        y += 20;
      }

      ctx.fillStyle = "#4ade80";
      const prompt = `root@${vm.name}:~# ${currentInput}${cursorOn ? "█" : ""}`;
      ctx.fillText(prompt, 16, y);
    };

    const runCmd = (cmd) => {
      lines.push(`root@${vm.name}:~# ${cmd}`);
      const c = cmd.trim();
      if (c === "help") {
        lines.push("Perintah simulasi VNC: help, uname, lscpu, free, ip, clear, reboot");
      } else if (c.startsWith("uname")) {
        lines.push(`Linux ${vm.name} 6.8.0-45-generic x86_64 GNU/Linux`);
      } else if (c === "lscpu") {
        lines.push(`Architecture: x86_64 | vCPU: ${vm.cpu.vcpus} | Mode: ${vm.cpu.mode}`);
      } else if (c.startsWith("free")) {
        lines.push(`Mem: ${vm.memory.memory_mb}Mi total | ${vm.memory_used_mb}Mi used | ${Math.max(64, vm.memory.memory_mb - vm.memory_used_mb)}Mi free`);
      } else if (c.startsWith("ip")) {
        lines.push(`enp1s0: ${vm.networks[0]?.ip_address || "192.168.122.41"}/24 (MAC ${vm.networks[0]?.mac || "52:54:00:xx:xx:xx"})`);
      } else if (c === "clear") {
        lines.length = 0;
      } else if (c === "reboot") {
        lines.push("Broadcast message: System is rebooting now...");
      } else if (c) {
        lines.push(`bash: ${c}: command not found`);
      }
      render();
    };

    const onKeyDown = (e) => {
      e.preventDefault();
      if (e.key === "Enter") {
        const cmd = currentInput;
        currentInput = "";
        runCmd(cmd);
      } else if (e.key === "Backspace") {
        currentInput = currentInput.slice(0, -1);
        render();
      } else if (e.key.length === 1 && !e.ctrlKey && !e.metaKey) {
        currentInput += e.key;
        render();
      }
    };

    canvas.addEventListener("keydown", onKeyDown);
    canvas.addEventListener("click", () => canvas.focus());
    const timer = setInterval(() => {
      cursorOn = !cursorOn;
      render();
    }, 550);

    this._demoTriggerReboot = () => {
      lines.push("[CTRL+ALT+DEL] Mengirim sinyal ACPI/Reboot ke Guest VM...");
      render();
    };

    this.demoCleanup = () => {
      clearInterval(timer);
      canvas.removeEventListener("keydown", onKeyDown);
      this._demoTriggerReboot = null;
    };

    render();
    canvas.focus();
    this.onStatus(`Terhubung VNC Demo (:${vm.graphics?.port || 5900})`, "running");
  }
}

export class SerialConsoleController {
  constructor(terminalEl, statusCallback) {
    this.terminalEl = terminalEl;
    this.onStatus = statusCallback || (() => {});
    this.ws = null;
    this._keyHandler = null;
  }

  disconnect() {
    if (this._keyHandler) {
      this.terminalEl.removeEventListener("keydown", this._keyHandler);
      this._keyHandler = null;
    }
    if (this.ws) {
      try {
        this.ws.close();
      } catch {
        // ignore
      }
      this.ws = null;
    }
    this.onStatus("Terputus", "shutoff");
  }

  connect(vm) {
    this.disconnect();
    this.terminalEl.textContent = "";
    if (vm.state !== "running") {
      this.terminalEl.textContent = `VM '${vm.name}' tidak sedang berjalan. Nyalakan VM untuk mengakses Serial Console.`;
      this.onStatus("VM Mati", "shutoff");
      return;
    }

    const proto = window.location.protocol === "https:" ? "wss" : "ws";
    const token = encodeURIComponent(getToken());
    const wsUrl = `${proto}://${window.location.host}/ws/serial/${encodeURIComponent(vm.name)}?token=${token}`;
    this.onStatus("Menghubungkan Serial...", "paused");

    const ws = new WebSocket(wsUrl);
    this.ws = ws;

    ws.onopen = () => {
      this.onStatus("Terhubung Serial (ttyS0)", "running");
      this.terminalEl.focus();
    };

    ws.onmessage = (ev) => {
      const txt = ev.data || "";
      if (txt.includes("\x1b[2J")) {
        this.terminalEl.textContent = "";
        return;
      }
      if (txt === "\b \b") {
        this.terminalEl.textContent = this.terminalEl.textContent.slice(0, -1);
      } else {
        this.terminalEl.textContent += txt;
      }
      this.terminalEl.scrollTop = this.terminalEl.scrollHeight;
    };

    ws.onclose = () => {
      this.onStatus("Serial Terputus", "shutoff");
    };

    this._keyHandler = (e) => {
      if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return;
      if (e.ctrlKey && e.key.toLowerCase() === "c") {
        e.preventDefault();
        this.ws.send("\x03");
        return;
      }
      if (e.key === "Enter") {
        e.preventDefault();
        this.ws.send("\r");
      } else if (e.key === "Backspace") {
        e.preventDefault();
        this.ws.send("\x7f");
      } else if (e.key.length === 1 && !e.ctrlKey && !e.metaKey) {
        e.preventDefault();
        this.ws.send(e.key);
      }
    };

    this.terminalEl.addEventListener("keydown", this._keyHandler);
  }
}
