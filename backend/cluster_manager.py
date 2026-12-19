import json
import os
import random
import secrets
import socket
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlparse

from .auth import DATA_DIR
from .models import (
    ClusterAddNodeRequest,
    ClusterCreateRequest,
    ClusterJoinRequest,
    ClusterMigrateRequest,
    ClusterNodeInfo,
    ClusterPeerRegisterRequest,
    ClusterStatus,
)

CLUSTER_FILE = DATA_DIR / "cluster.json"


def _extract_host(url: str) -> str:
    try:
        parsed = urlparse(url)
        return parsed.hostname or url
    except Exception:
        return url


def _http_json(method: str, url: str, payload: Optional[dict] = None, token: Optional[str] = None, timeout: float = 3.0) -> dict:
    headers = {"Accept": "application/json"}
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    if token:
        headers["X-Cluster-Token"] = token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw else {}


class ClusterManager:
    """Manages multi-node HaluBox cluster membership, health polling, and VM migration."""

    def __init__(self, path: Path = CLUSTER_FILE):
        self.path = path
        self.state: dict = {
            "enabled": False,
            "cluster_name": None,
            "role": "standalone",
            "local_node_id": None,
            "primary_url": None,
            "join_token": None,
            "created_at": 0,
            "nodes": [],
        }
        self._load()

    def _load(self):
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self.state.update(data)
            except Exception:
                pass

    def _save(self):
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.state, indent=2), encoding="utf-8")

    def verify_cluster_token(self, token: Optional[str]) -> bool:
        expected = self.state.get("join_token")
        if not self.state.get("enabled") or not expected or not token:
            return False
        return secrets.compare_digest(str(expected), str(token))

    def create_cluster(self, req: ClusterCreateRequest) -> dict:
        if self.state.get("enabled"):
            raise ValueError(f"Node ini sudah tergabung dalam cluster '{self.state.get('cluster_name')}'")
        node_id = str(uuid.uuid4())[:8]
        token = f"hb-join-{secrets.token_hex(16)}"
        adv_url = req.advertise_url.rstrip("/")
        now = int(time.time())
        self.state = {
            "enabled": True,
            "cluster_name": req.cluster_name.strip(),
            "role": "primary",
            "local_node_id": node_id,
            "primary_url": adv_url,
            "join_token": token,
            "created_at": now,
            "nodes": [
                {
                    "node_id": node_id,
                    "name": req.node_name.strip(),
                    "url": adv_url,
                    "ssh_host": (req.ssh_host or "").strip() or _extract_host(adv_url),
                    "role": "primary",
                    "simulated": False,
                }
            ],
        }
        self._save()
        return self.state

    def join_cluster(self, req: ClusterJoinRequest) -> dict:
        if self.state.get("enabled"):
            raise ValueError(f"Node ini sudah tergabung dalam cluster '{self.state.get('cluster_name')}'")
        primary_url = req.primary_url.rstrip("/")
        adv_url = req.advertise_url.rstrip("/")
        node_id = str(uuid.uuid4())[:8]
        ssh_host = (req.ssh_host or "").strip() or _extract_host(adv_url)

        try:
            resp = _http_json(
                "POST",
                f"{primary_url}/api/cluster/register-node",
                payload={
                    "node_id": node_id,
                    "name": req.node_name.strip(),
                    "url": adv_url,
                    "ssh_host": ssh_host,
                },
                token=req.join_token.strip(),
                timeout=5.0,
            )
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="ignore")
            raise ValueError(f"Gagal bergabung ke Primary Node ({exc.code}): {detail or exc.reason}")
        except Exception as exc:
            raise ValueError(f"Tidak dapat menghubungi Primary Node di {primary_url}: {exc}")

        self.state = {
            "enabled": True,
            "cluster_name": resp.get("cluster_name", "halubox-cluster"),
            "role": "worker",
            "local_node_id": node_id,
            "primary_url": primary_url,
            "join_token": req.join_token.strip(),
            "created_at": int(resp.get("created_at") or time.time()),
            "nodes": resp.get("nodes") or [
                {
                    "node_id": node_id,
                    "name": req.node_name.strip(),
                    "url": adv_url,
                    "ssh_host": ssh_host,
                    "role": "worker",
                    "simulated": False,
                }
            ],
        }
        self._save()
        return self.state

    def register_peer_node(self, req: ClusterPeerRegisterRequest) -> dict:
        if not self.state.get("enabled"):
            raise ValueError("Node ini belum menjalankan cluster")
        nodes: List[dict] = self.state.setdefault("nodes", [])
        # Replace existing node with same name or url
        nodes[:] = [n for n in nodes if n["node_id"] != req.node_id and n["url"].rstrip("/") != req.url.rstrip("/")]
        nodes.append(
            {
                "node_id": req.node_id,
                "name": req.name.strip(),
                "url": req.url.rstrip("/"),
                "ssh_host": (req.ssh_host or "").strip() or _extract_host(req.url),
                "role": "worker",
                "simulated": False,
            }
        )
        self._save()
        return {
            "cluster_name": self.state["cluster_name"],
            "created_at": self.state["created_at"],
            "nodes": self.state["nodes"],
        }

    def add_node_manual(self, req: ClusterAddNodeRequest) -> dict:
        if not self.state.get("enabled"):
            raise ValueError("Buat atau gabung ke cluster terlebih dahulu")
        nodes: List[dict] = self.state.setdefault("nodes", [])
        clean_url = req.url.rstrip("/")
        if any(n["name"].lower() == req.name.strip().lower() for n in nodes):
            raise ValueError(f"Node dengan nama '{req.name}' sudah ada di cluster")
        node = {
            "node_id": str(uuid.uuid4())[:8],
            "name": req.name.strip(),
            "url": clean_url,
            "ssh_host": (req.ssh_host or "").strip() or _extract_host(clean_url),
            "role": req.role,
            "simulated": req.simulated,
        }
        nodes.append(node)
        self._save()
        return node

    def remove_node(self, node_id: str) -> dict:
        if not self.state.get("enabled"):
            raise ValueError("Cluster tidak aktif")
        if node_id == self.state.get("local_node_id"):
            raise ValueError("Gunakan tombol 'Keluar / Bubarkan Cluster' untuk melepas node lokal")
        nodes: List[dict] = self.state.get("nodes", [])
        before = len(nodes)
        self.state["nodes"] = [n for n in nodes if n["node_id"] != node_id]
        if len(self.state["nodes"]) == before:
            raise KeyError(f"Node '{node_id}' tidak ditemukan di cluster")
        self._save()
        return {"removed": node_id}

    def rotate_token(self) -> str:
        if not self.state.get("enabled"):
            raise ValueError("Cluster tidak aktif")
        new_token = f"hb-join-{secrets.token_hex(16)}"
        self.state["join_token"] = new_token
        self._save()
        return new_token

    def leave_cluster(self) -> dict:
        old_name = self.state.get("cluster_name")
        self.state = {
            "enabled": False,
            "cluster_name": None,
            "role": "standalone",
            "local_node_id": None,
            "primary_url": None,
            "join_token": None,
            "created_at": 0,
            "nodes": [],
        }
        self._save()
        return {"left": old_name}

    def _probe_node(self, node: dict, local_host_info, token: Optional[str]) -> ClusterNodeInfo:
        now = int(time.time())
        is_local = node["node_id"] == self.state.get("local_node_id")

        if is_local:
            return ClusterNodeInfo(
                node_id=node["node_id"],
                name=node["name"],
                url=node["url"],
                ssh_host=node.get("ssh_host"),
                role=node.get("role", "primary"),
                is_local=True,
                status="online",
                hypervisor=local_host_info.hypervisor,
                cpu_cores=local_host_info.cpu_cores,
                cpu_usage_pct=local_host_info.cpu_usage_pct,
                memory_total_mb=local_host_info.memory_total_mb,
                memory_used_mb=local_host_info.memory_used_mb,
                vms_total=local_host_info.vms_total,
                vms_running=local_host_info.vms_running,
                last_seen=now,
            )

        if node.get("simulated"):
            return ClusterNodeInfo(
                node_id=node["node_id"],
                name=node["name"],
                url=node["url"],
                ssh_host=node.get("ssh_host"),
                role=node.get("role", "worker"),
                is_local=False,
                status="online",
                hypervisor="QEMU/KVM 8.2.2 (Simulated Peer)",
                cpu_cores=8,
                cpu_usage_pct=round(random.uniform(8.0, 29.0), 1),
                memory_total_mb=16384,
                memory_used_mb=4608,
                vms_total=2,
                vms_running=1,
                last_seen=now,
            )

        try:
            data = _http_json(
                "GET",
                f"{node['url'].rstrip('/')}/api/cluster/node-metrics",
                token=token,
                timeout=2.5,
            )
            return ClusterNodeInfo(
                node_id=node["node_id"],
                name=node["name"],
                url=node["url"],
                ssh_host=node.get("ssh_host"),
                role=node.get("role", "worker"),
                is_local=False,
                status="online",
                hypervisor=data.get("hypervisor", "QEMU/KVM"),
                cpu_cores=int(data.get("cpu_cores", 0)),
                cpu_usage_pct=float(data.get("cpu_usage_pct", 0.0)),
                memory_total_mb=int(data.get("memory_total_mb", 0)),
                memory_used_mb=int(data.get("memory_used_mb", 0)),
                vms_total=int(data.get("vms_total", 0)),
                vms_running=int(data.get("vms_running", 0)),
                last_seen=now,
            )
        except Exception as exc:
            return ClusterNodeInfo(
                node_id=node["node_id"],
                name=node["name"],
                url=node["url"],
                ssh_host=node.get("ssh_host"),
                role=node.get("role", "worker"),
                is_local=False,
                status="offline",
                last_seen=0,
                error=str(exc),
            )

    def get_status(self, local_host_info, include_token: bool = False) -> ClusterStatus:
        if not self.state.get("enabled"):
            return ClusterStatus(enabled=False, role="standalone")

        raw_nodes = self.state.get("nodes", [])
        token = self.state.get("join_token")

        if len(raw_nodes) <= 1:
            probed = [self._probe_node(n, local_host_info, token) for n in raw_nodes]
        else:
            with ThreadPoolExecutor(max_workers=min(8, len(raw_nodes))) as ex:
                probed = list(ex.map(lambda n: self._probe_node(n, local_host_info, token), raw_nodes))

        online_nodes = [n for n in probed if n.status == "online"]
        return ClusterStatus(
            enabled=True,
            cluster_name=self.state.get("cluster_name"),
            role=self.state.get("role", "primary"),
            local_node_id=self.state.get("local_node_id"),
            primary_url=self.state.get("primary_url"),
            join_token=token if include_token else None,
            created_at=int(self.state.get("created_at", 0)),
            nodes_total=len(probed),
            nodes_online=len(online_nodes),
            total_cpu_cores=sum(n.cpu_cores for n in online_nodes),
            total_memory_mb=sum(n.memory_total_mb for n in online_nodes),
            used_memory_mb=sum(n.memory_used_mb for n in online_nodes),
            total_vms=sum(n.vms_total for n in online_nodes),
            running_vms=sum(n.vms_running for n in online_nodes),
            nodes=probed,
        )

    def migrate_vm(self, req: ClusterMigrateRequest, kvm_manager) -> dict:
        if not self.state.get("enabled"):
            raise ValueError("Cluster belum diaktifkan")
        target = next((n for n in self.state.get("nodes", []) if n["node_id"] == req.target_node_id), None)
        if target is None:
            raise KeyError(f"Node tujuan '{req.target_node_id}' tidak ditemukan di cluster")
        if target["node_id"] == self.state.get("local_node_id"):
            raise ValueError("Node tujuan tidak boleh sama dengan node lokal")

        vm = kvm_manager.get_vm(req.vm_name)

        if kvm_manager.mode == "demo" or target.get("simulated"):
            return {
                "status": "ok",
                "mode": "simulated",
                "vm_name": vm.name,
                "target_node": target["name"],
                "message": f"[Simulasi] VM '{vm.name}' berhasil dimigrasikan ke node '{target['name']}' ({'Live' if req.live else 'Offline'}).",
            }

        dest_host = target.get("ssh_host") or _extract_host(target["url"])
        dest_uri = f"qemu+ssh://{req.ssh_user}@{dest_host}/system"
        cmd = ["virsh", "migrate", "--persistent", "--undefinesource"]
        if req.live and vm.state == "running":
            cmd.append("--live")
        else:
            cmd.append("--offline")
        if req.copy_storage:
            cmd.append("--copy-storage-all")
        cmd.extend([req.vm_name, dest_uri])

        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
            if proc.returncode != 0:
                err_msg = (proc.stderr or proc.stdout or "virsh migrate gagal").strip()
                raise RuntimeError(err_msg)
        except subprocess.TimeoutExpired:
            raise RuntimeError("Proses migrasi melebihi batas waktu (10 menit)")

        return {
            "status": "ok",
            "mode": "libvirt",
            "vm_name": req.vm_name,
            "target_node": target["name"],
            "dest_uri": dest_uri,
            "message": f"VM '{req.vm_name}' berhasil dimigrasikan ke node '{target['name']}'.",
        }


cluster_manager = ClusterManager()
