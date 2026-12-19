const BASE = "/api";
const TOKEN_KEY = "kvm_jwt_token";

let unauthorizedHandler = null;

export function setUnauthorizedHandler(fn) {
  unauthorizedHandler = fn;
}

export function getToken() {
  return localStorage.getItem(TOKEN_KEY) || "";
}

export function setToken(token) {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

async function req(method, path, body = null, skipAuth = false) {
  const opts = { method, headers: {} };
  const token = getToken();
  if (!skipAuth && token) {
    opts.headers["Authorization"] = `Bearer ${token}`;
  }
  if (body !== null) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(`${BASE}${path}`, opts);
  if (res.status === 401 && !skipAuth) {
    setToken("");
    if (unauthorizedHandler) unauthorizedHandler();
  }
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      if (data.detail) {
        if (typeof data.detail === "string") {
          msg = data.detail;
        } else if (Array.isArray(data.detail)) {
          msg = data.detail
            .map((e) => {
              const field = Array.isArray(e.loc) ? e.loc[e.loc.length - 1] : "";
              return field ? `${field}: ${e.msg}` : e.msg || JSON.stringify(e);
            })
            .join("; ");
        } else {
          msg = JSON.stringify(data.detail);
        }
      }
    } catch {
      const txt = await res.text();
      if (txt) msg = txt;
    }
    throw new Error(msg);
  }
  const ct = res.headers.get("content-type") || "";
  if (ct.includes("application/json")) return res.json();
  return res.text();
}

export function uploadIso(poolName, file, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${BASE}/storage/pools/${encodeURIComponent(poolName)}/upload-iso`);
    const token = getToken();
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);

    xhr.upload.onprogress = (ev) => {
      if (ev.lengthComputable && onProgress) {
        onProgress(Math.round((ev.loaded / ev.total) * 100), ev.loaded, ev.total);
      }
    };
    xhr.onload = () => {
      if (xhr.status === 401) {
        setToken("");
        if (unauthorizedHandler) unauthorizedHandler();
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText));
        } catch {
          resolve({ filename: file.name });
        }
      } else {
        let msg = `Upload gagal (HTTP ${xhr.status})`;
        try {
          const data = JSON.parse(xhr.responseText);
          if (data.detail) msg = data.detail;
        } catch {
          // ignore
        }
        reject(new Error(msg));
      }
    };
    xhr.onerror = () => reject(new Error("Kesalahan jaringan saat mengunggah ISO"));

    const fd = new FormData();
    fd.append("file", file);
    xhr.send(fd);
  });
}

export function importOva(formData, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${BASE}/vms/import-ova`);
    const token = getToken();
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);

    xhr.upload.onprogress = (ev) => {
      if (ev.lengthComputable && onProgress) {
        onProgress(Math.round((ev.loaded / ev.total) * 100), ev.loaded, ev.total);
      }
    };
    xhr.onload = () => {
      if (xhr.status === 401) {
        setToken("");
        if (unauthorizedHandler) unauthorizedHandler();
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText));
        } catch {
          resolve({});
        }
      } else {
        let msg = `Import OVA gagal (HTTP ${xhr.status})`;
        try {
          const data = JSON.parse(xhr.responseText);
          if (data.detail) msg = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
        } catch {
          // ignore
        }
        reject(new Error(msg));
      }
    };
    xhr.onerror = () => reject(new Error("Kesalahan jaringan saat mengimpor file .ova"));
    xhr.send(formData);
  });
}

export const api = {
  // Auth & Users
  login: (username, password) => req("POST", "/auth/login", { username, password }, true),
  me: () => req("GET", "/auth/me"),
  changePassword: (old_password, new_password) =>
    req("POST", "/auth/change-password", { old_password, new_password }),
  listUsers: () => req("GET", "/users"),
  createUser: (payload) => req("POST", "/users", payload),
  updateUser: (username, payload) => req("PUT", `/users/${encodeURIComponent(username)}`, payload),
  deleteUser: (username) => req("DELETE", `/users/${encodeURIComponent(username)}`),

  // Host & VMs
  getHost: () => req("GET", "/host"),
  reconnectLibvirt: () => req("POST", "/host/reconnect-libvirt"),
  listVms: () => req("GET", "/vms"),
  getVm: (name) => req("GET", `/vms/${encodeURIComponent(name)}`),
  createVm: (payload) => req("POST", "/vms", payload),
  importOva,
  deleteVm: (name, removeStorage = false) =>
    req("DELETE", `/vms/${encodeURIComponent(name)}?remove_storage=${removeStorage}`),
  vmAction: (name, action) => req("POST", `/vms/${encodeURIComponent(name)}/action/${action}`),
  optimizeWindows: (name, payload) =>
    req("POST", `/vms/${encodeURIComponent(name)}/optimize-windows`, payload),

  getVmXml: (name) => req("GET", `/vms/${encodeURIComponent(name)}/xml`),
  updateVmXml: (name, xml) => req("PUT", `/vms/${encodeURIComponent(name)}/xml`, { xml }),

  // Snapshots
  listSnapshots: (name) => req("GET", `/vms/${encodeURIComponent(name)}/snapshots`),
  createSnapshot: (name, payload) => req("POST", `/vms/${encodeURIComponent(name)}/snapshots`, payload),
  revertSnapshot: (name, snapName) =>
    req("POST", `/vms/${encodeURIComponent(name)}/snapshots/${encodeURIComponent(snapName)}/revert`),
  deleteSnapshot: (name, snapName) =>
    req("DELETE", `/vms/${encodeURIComponent(name)}/snapshots/${encodeURIComponent(snapName)}`),

  // CPU & Memory
  updateCpu: (name, cfg) => req("PUT", `/vms/${encodeURIComponent(name)}/cpu`, cfg),
  updateMemory: (name, cfg) => req("PUT", `/vms/${encodeURIComponent(name)}/memory`, cfg),

  // Disks & ISO
  attachDisk: (name, payload) => req("POST", `/vms/${encodeURIComponent(name)}/disks`, payload),
  detachDisk: (name, target) => req("DELETE", `/vms/${encodeURIComponent(name)}/disks/${encodeURIComponent(target)}`),
  resizeDisk: (name, target, newSizeGb) =>
    req("POST", `/vms/${encodeURIComponent(name)}/disks/${encodeURIComponent(target)}/resize`, {
      new_size_gb: newSizeGb,
    }),
  mountIso: (name, target, isoPath) =>
    req("POST", `/vms/${encodeURIComponent(name)}/iso`, { target, iso_path: isoPath || null }),

  // NICs
  attachNic: (name, payload) => req("POST", `/vms/${encodeURIComponent(name)}/nics`, payload),
  updateNic: (name, mac, payload) =>
    req("PUT", `/vms/${encodeURIComponent(name)}/nics/${encodeURIComponent(mac)}`, payload),
  detachNic: (name, mac) => req("DELETE", `/vms/${encodeURIComponent(name)}/nics/${encodeURIComponent(mac)}`),

  // Storage Pools & Networks
  listPools: () => req("GET", "/storage/pools"),
  createPool: (payload) => req("POST", "/storage/pools", payload),
  poolAction: (pool, action) => req("POST", `/storage/pools/${encodeURIComponent(pool)}/action/${action}`),
  deletePool: (pool) => req("DELETE", `/storage/pools/${encodeURIComponent(pool)}`),
  createVolume: (pool, payload) => req("POST", `/storage/pools/${encodeURIComponent(pool)}/volumes`, payload),
  deleteVolume: (pool, vol) =>
    req("DELETE", `/storage/pools/${encodeURIComponent(pool)}/volumes/${encodeURIComponent(vol)}`),
  uploadIso,

  listNetworks: () => req("GET", "/networks"),
  createNetwork: (payload) => req("POST", "/networks", payload),
  networkAction: (name, action) => req("POST", `/networks/${encodeURIComponent(name)}/action/${action}`),
  deleteNetwork: (name) => req("DELETE", `/networks/${encodeURIComponent(name)}`),

  // Cluster
  getClusterStatus: () => req("GET", "/cluster/status"),
  createCluster: (payload) => req("POST", "/cluster/create", payload),
  joinCluster: (payload) => req("POST", "/cluster/join", payload),
  addClusterNode: (payload) => req("POST", "/cluster/nodes", payload),
  removeClusterNode: (nodeId) => req("DELETE", `/cluster/nodes/${encodeURIComponent(nodeId)}`),
  rotateClusterToken: () => req("POST", "/cluster/rotate-token"),
  leaveCluster: () => req("POST", "/cluster/leave"),
  migrateVm: (payload) => req("POST", "/cluster/migrate", payload),
};
