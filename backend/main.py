import logging
import os
import re
import tempfile
import time
from pathlib import Path
from typing import List, Optional

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, UploadFile, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .auth import (
    create_access_token,
    get_current_user,
    require_admin,
    require_operator,
    user_store,
    verify_ws_token,
)
from .cluster_manager import cluster_manager
from .libvirt_manager import LibvirtManager
from .mock_manager import MockKvmManager
from .models import (
    ChangePasswordRequest,
    ClusterAddNodeRequest,
    ClusterCreateRequest,
    ClusterJoinRequest,
    ClusterMigrateRequest,
    ClusterPeerRegisterRequest,
    ClusterStatus,
    CpuConfig,
    DiskAttachRequest,
    DiskResizeRequest,
    HostInfo,
    IsoMountRequest,
    IsoUploadResponse,
    LoginRequest,
    MemoryConfig,
    NicAttachRequest,
    NicUpdateRequest,
    SnapshotCreateRequest,
    SnapshotInfo,
    StoragePoolCreateRequest,
    StoragePoolInfo,
    TokenResponse,
    UserCreateRequest,
    UserInfo,
    UserUpdateRequest,
    VirtualNetworkCreateRequest,
    VirtualNetworkInfo,
    VmCreateRequest,
    VmDetail,
    VmSummary,
    VolumeCreateRequest,
    WindowsOptimizeRequest,
)
from .vnc_proxy import proxy_serial_websocket, proxy_vnc_websocket

logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
logger = logging.getLogger("halubox")

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"


def _init_manager(retries: int = 3):
    force_demo = os.environ.get("KVM_DEMO_MODE", "").lower() in ("1", "true", "yes")
    uri = os.environ.get("LIBVIRT_URI", "qemu:///system")
    if force_demo:
        logger.info("KVM_DEMO_MODE aktif -> menggunakan MockKvmManager (Simulasi)")
        return MockKvmManager(libvirt_uri=uri, libvirt_error="KVM_DEMO_MODE=1 diaktifkan secara manual")

    last_err = ""
    for attempt in range(1, max(1, retries) + 1):
        try:
            mgr = LibvirtManager(uri=uri)
            logger.info("Terhubung ke libvirt (%s) -> Mode Produksi KVM aktif", uri)
            return mgr
        except Exception as exc:
            last_err = str(exc)
            if attempt < retries:
                time.sleep(0.6)

    logger.warning("Libvirt tidak tersedia (%s) -> beralih otomatis ke Demo Mode", last_err)
    return MockKvmManager(libvirt_uri=uri, libvirt_error=last_err)


manager = _init_manager(retries=3)

app = FastAPI(
    title="HaluBox",
    description="Simple KVM Web-Based Manager",
    version="1.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _handle_err(exc: Exception):
    if isinstance(exc, HTTPException):
        raise exc
    if isinstance(exc, KeyError):
        raise HTTPException(status_code=404, detail=str(exc).strip("'\""))
    if isinstance(exc, ValueError):
        raise HTTPException(status_code=400, detail=str(exc))
    raise HTTPException(status_code=500, detail=str(exc))


# ---------------- Auth & User Management ----------------
@app.post("/api/auth/login", response_model=TokenResponse)
def api_login(req: LoginRequest):
    user = user_store.authenticate(req.username.strip(), req.password)
    if not user:
        raise HTTPException(status_code=401, detail="Username atau password salah")
    token = create_access_token(user["username"], user["role"])
    return TokenResponse(access_token=token, user=UserInfo(**user))


@app.get("/api/auth/me", response_model=UserInfo)
def api_me(current_user: dict = Depends(get_current_user)):
    return UserInfo(**current_user)


@app.post("/api/auth/change-password")
def api_change_password(req: ChangePasswordRequest, current_user: dict = Depends(get_current_user)):
    verified = user_store.authenticate(current_user["username"], req.old_password)
    if not verified:
        raise HTTPException(status_code=400, detail="Password lama tidak sesuai")
    try:
        user_store.update_user(current_user["username"], password=req.new_password)
        return {"status": "ok", "message": "Password berhasil diubah"}
    except Exception as exc:
        _handle_err(exc)


@app.get("/api/users", response_model=List[UserInfo])
def api_list_users(_admin: dict = Depends(require_admin)):
    return [UserInfo(**u) for u in user_store.list_users()]


@app.post("/api/users", response_model=UserInfo)
def api_create_user(req: UserCreateRequest, _admin: dict = Depends(require_admin)):
    try:
        u = user_store.create_user(req.username, req.password, req.role, req.full_name)
        return UserInfo(**u)
    except Exception as exc:
        _handle_err(exc)


@app.put("/api/users/{username}", response_model=UserInfo)
def api_update_user(username: str, req: UserUpdateRequest, _admin: dict = Depends(require_admin)):
    try:
        u = user_store.update_user(
            username,
            role=req.role,
            full_name=req.full_name,
            password=req.password,
            active=req.active,
        )
        return UserInfo(**u)
    except Exception as exc:
        _handle_err(exc)


@app.delete("/api/users/{username}")
def api_delete_user(username: str, admin: dict = Depends(require_admin)):
    try:
        return user_store.delete_user(username, actor_username=admin["username"])
    except Exception as exc:
        _handle_err(exc)


# ---------------- Host ----------------
@app.get("/api/host", response_model=HostInfo)
def api_host_info(_user: dict = Depends(get_current_user)):
    try:
        return manager.get_host_info()
    except Exception as exc:
        _handle_err(exc)


@app.post("/api/host/reconnect-libvirt", response_model=HostInfo)
def api_reconnect_libvirt(_user: dict = Depends(require_operator)):
    global manager
    uri = os.environ.get("LIBVIRT_URI", "qemu:///system")
    try:
        manager = LibvirtManager(uri=uri)
        logger.info("Berhasil terhubung ulang ke libvirt (%s)", uri)
        return manager.get_host_info()
    except Exception as exc:
        manager = MockKvmManager(libvirt_uri=uri, libvirt_error=str(exc))
        raise HTTPException(
            status_code=503,
            detail=f"Gagal terhubung ke libvirt ({uri}): {exc}",
        )


# ---------------- VMs ----------------
@app.get("/api/vms", response_model=List[VmSummary])
def api_list_vms(_user: dict = Depends(get_current_user)):
    try:
        return manager.list_vms()
    except Exception as exc:
        _handle_err(exc)


@app.post("/api/vms", response_model=VmDetail)
def api_create_vm(req: VmCreateRequest, _user: dict = Depends(require_operator)):
    try:
        return manager.create_vm(req)
    except Exception as exc:
        _handle_err(exc)


@app.post("/api/vms/import-ova", response_model=VmDetail)
async def api_import_ova(
    file: Optional[UploadFile] = File(default=None),
    ova_path: Optional[str] = Form(default=None),
    name: Optional[str] = Form(default=None),
    storage_pool: str = Form(default="default"),
    disk_bus: str = Form(default="sata"),
    nic_model: str = Form(default="e1000e"),
    network_type: str = Form(default="network"),
    network_source: str = Form(default="default"),
    vcpus: Optional[int] = Form(default=None),
    memory_mb: Optional[int] = Form(default=None),
    firmware: str = Form(default="bios"),
    os_type: str = Form(default="linux"),
    start_after_import: bool = Form(default=False),
    _user: dict = Depends(require_operator),
):
    tmp_ova_path = None
    try:
        if file is not None and file.filename:
            if not file.filename.lower().endswith(".ova"):
                raise HTTPException(status_code=400, detail="File harus berformat .ova")
            fd, tmp_ova_path = tempfile.mkstemp(prefix="halubox-upload-", suffix=".ova")
            with os.fdopen(fd, "wb") as out_f:
                while True:
                    chunk = await file.read(1024 * 1024)
                    if not chunk:
                        break
                    out_f.write(chunk)
            await file.close()
            source_ova = tmp_ova_path
        elif ova_path and ova_path.strip():
            source_ova = ova_path.strip()
            if not source_ova.lower().endswith(".ova"):
                raise HTTPException(status_code=400, detail="Path file harus berformat .ova")
        else:
            raise HTTPException(status_code=400, detail="Pilih file .ova untuk diunggah atau isi path file .ova di server")

        return manager.import_ova(
            ova_path=source_ova,
            name=(name or "").strip() or None,
            storage_pool=storage_pool,
            disk_bus=disk_bus,
            nic_model=nic_model,
            network_type=network_type,
            network_source=network_source,
            vcpus=vcpus,
            memory_mb=memory_mb,
            firmware=firmware,
            os_type=os_type,
            start_after_import=start_after_import,
        )
    except Exception as exc:
        _handle_err(exc)
    finally:
        if tmp_ova_path and os.path.exists(tmp_ova_path):
            try:
                os.remove(tmp_ova_path)
            except OSError:
                pass


@app.get("/api/vms/{name}", response_model=VmDetail)
def api_get_vm(name: str, _user: dict = Depends(get_current_user)):
    try:
        return manager.get_vm(name)
    except Exception as exc:
        _handle_err(exc)


@app.delete("/api/vms/{name}")
def api_delete_vm(
    name: str,
    remove_storage: bool = Query(default=False),
    _user: dict = Depends(require_operator),
):
    try:
        return manager.delete_vm(name, remove_storage=remove_storage)
    except Exception as exc:
        _handle_err(exc)


@app.post("/api/vms/{name}/action/{action}", response_model=VmDetail)
def api_vm_action(name: str, action: str, _user: dict = Depends(require_operator)):
    try:
        return manager.vm_action(name, action)
    except Exception as exc:
        _handle_err(exc)


@app.post("/api/vms/{name}/optimize-windows", response_model=VmDetail)
def api_optimize_windows(name: str, req: WindowsOptimizeRequest, _user: dict = Depends(require_operator)):
    try:
        return manager.optimize_windows(name, req)
    except Exception as exc:
        _handle_err(exc)


class XmlPayload(BaseModel):
    xml: str


@app.get("/api/vms/{name}/xml", response_class=PlainTextResponse)
def api_get_vm_xml(name: str, _user: dict = Depends(get_current_user)):
    try:
        return manager.get_vm_xml(name)
    except Exception as exc:
        _handle_err(exc)


@app.put("/api/vms/{name}/xml", response_model=VmDetail)
def api_update_vm_xml(name: str, payload: XmlPayload, _user: dict = Depends(require_operator)):
    try:
        return manager.update_vm_xml(name, payload.xml)
    except Exception as exc:
        _handle_err(exc)


# ---------------- VM Snapshots ----------------
@app.get("/api/vms/{name}/snapshots", response_model=List[SnapshotInfo])
def api_list_snapshots(name: str, _user: dict = Depends(get_current_user)):
    try:
        return manager.list_snapshots(name)
    except Exception as exc:
        _handle_err(exc)


@app.post("/api/vms/{name}/snapshots", response_model=SnapshotInfo)
def api_create_snapshot(name: str, req: SnapshotCreateRequest, _user: dict = Depends(require_operator)):
    try:
        return manager.create_snapshot(name, req)
    except Exception as exc:
        _handle_err(exc)


@app.post("/api/vms/{name}/snapshots/{snap_name}/revert", response_model=VmDetail)
def api_revert_snapshot(name: str, snap_name: str, _user: dict = Depends(require_operator)):
    try:
        return manager.revert_snapshot(name, snap_name)
    except Exception as exc:
        _handle_err(exc)


@app.delete("/api/vms/{name}/snapshots/{snap_name}")
def api_delete_snapshot(name: str, snap_name: str, _user: dict = Depends(require_operator)):
    try:
        return manager.delete_snapshot(name, snap_name)
    except Exception as exc:
        _handle_err(exc)


# ---------------- CPU & Memory ----------------
@app.put("/api/vms/{name}/cpu", response_model=VmDetail)
def api_update_cpu(name: str, cfg: CpuConfig, _user: dict = Depends(require_operator)):
    try:
        return manager.update_cpu(name, cfg)
    except Exception as exc:
        _handle_err(exc)


@app.put("/api/vms/{name}/memory", response_model=VmDetail)
def api_update_memory(name: str, cfg: MemoryConfig, _user: dict = Depends(require_operator)):
    try:
        return manager.update_memory(name, cfg)
    except Exception as exc:
        _handle_err(exc)


# ---------------- VM Disks & ISO ----------------
@app.post("/api/vms/{name}/disks", response_model=VmDetail)
def api_attach_disk(name: str, req: DiskAttachRequest, _user: dict = Depends(require_operator)):
    try:
        return manager.attach_disk(name, req)
    except Exception as exc:
        _handle_err(exc)


@app.delete("/api/vms/{name}/disks/{target}", response_model=VmDetail)
def api_detach_disk(name: str, target: str, _user: dict = Depends(require_operator)):
    try:
        return manager.detach_disk(name, target)
    except Exception as exc:
        _handle_err(exc)


@app.post("/api/vms/{name}/disks/{target}/resize", response_model=VmDetail)
def api_resize_disk(name: str, target: str, req: DiskResizeRequest, _user: dict = Depends(require_operator)):
    try:
        return manager.resize_disk(name, target, req)
    except Exception as exc:
        _handle_err(exc)


@app.post("/api/vms/{name}/iso", response_model=VmDetail)
def api_mount_iso(name: str, req: IsoMountRequest, _user: dict = Depends(require_operator)):
    try:
        return manager.mount_iso(name, req)
    except Exception as exc:
        _handle_err(exc)


# ---------------- VM NICs ----------------
@app.post("/api/vms/{name}/nics", response_model=VmDetail)
def api_attach_nic(name: str, req: NicAttachRequest, _user: dict = Depends(require_operator)):
    try:
        return manager.attach_nic(name, req)
    except Exception as exc:
        _handle_err(exc)


@app.put("/api/vms/{name}/nics/{mac}", response_model=VmDetail)
def api_update_nic(name: str, mac: str, req: NicUpdateRequest, _user: dict = Depends(require_operator)):
    try:
        return manager.update_nic(name, mac, req)
    except Exception as exc:
        _handle_err(exc)


@app.delete("/api/vms/{name}/nics/{mac}", response_model=VmDetail)
def api_detach_nic(name: str, mac: str, _user: dict = Depends(require_operator)):
    try:
        return manager.detach_nic(name, mac)
    except Exception as exc:
        _handle_err(exc)


# ---------------- Host Storage Pools & ISO Upload ----------------
@app.get("/api/storage/pools", response_model=List[StoragePoolInfo])
def api_list_pools(_user: dict = Depends(get_current_user)):
    try:
        return manager.list_storage_pools()
    except Exception as exc:
        _handle_err(exc)


@app.post("/api/storage/pools", response_model=StoragePoolInfo)
def api_create_pool(req: StoragePoolCreateRequest, _user: dict = Depends(require_operator)):
    try:
        return manager.create_storage_pool(req)
    except Exception as exc:
        _handle_err(exc)


@app.post("/api/storage/pools/{pool_name}/action/{action}", response_model=StoragePoolInfo)
def api_pool_action(pool_name: str, action: str, _user: dict = Depends(require_operator)):
    try:
        return manager.storage_pool_action(pool_name, action)
    except Exception as exc:
        _handle_err(exc)


@app.delete("/api/storage/pools/{pool_name}")
def api_delete_pool(pool_name: str, _user: dict = Depends(require_operator)):
    try:
        return manager.delete_storage_pool(pool_name)
    except Exception as exc:
        _handle_err(exc)


@app.post("/api/storage/pools/{pool_name}/volumes", response_model=StoragePoolInfo)
def api_create_volume(pool_name: str, req: VolumeCreateRequest, _user: dict = Depends(require_operator)):
    try:
        return manager.create_volume(pool_name, req)
    except Exception as exc:
        _handle_err(exc)


@app.delete("/api/storage/pools/{pool_name}/volumes/{vol_name}")
def api_delete_volume(pool_name: str, vol_name: str, _user: dict = Depends(require_operator)):
    try:
        return manager.delete_volume(pool_name, vol_name)
    except Exception as exc:
        _handle_err(exc)


@app.post("/api/storage/pools/{pool_name}/upload-iso", response_model=IsoUploadResponse)
async def api_upload_iso(
    pool_name: str,
    file: UploadFile = File(...),
    _user: dict = Depends(require_operator),
):
    raw_name = os.path.basename(file.filename or "")
    safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", raw_name)
    if not safe_name.lower().endswith(".iso"):
        raise HTTPException(status_code=400, detail="Hanya file berformat .iso yang diperbolehkan")

    try:
        total_bytes = 0
        chunk_size = 1024 * 1024  # 1 MiB streaming chunks

        if manager.mode == "demo":
            while True:
                chunk = await file.read(chunk_size)
                if not chunk:
                    break
                total_bytes += len(chunk)
            dest_path = manager.register_demo_iso(pool_name, safe_name, total_bytes)
        else:
            pool_dir = manager.get_pool_target_path(pool_name)
            os.makedirs(pool_dir, exist_ok=True)
            dest_path = os.path.join(pool_dir, safe_name)
            with open(dest_path, "wb") as out_f:
                while True:
                    chunk = await file.read(chunk_size)
                    if not chunk:
                        break
                    out_f.write(chunk)
                    total_bytes += len(chunk)
            manager.refresh_pool(pool_name)

        return IsoUploadResponse(
            pool=pool_name,
            filename=safe_name,
            path=dest_path,
            size_mb=round(total_bytes / (1024 * 1024), 2),
        )
    except Exception as exc:
        _handle_err(exc)
    finally:
        await file.close()


# ---------------- Host Virtual Networks ----------------
@app.get("/api/networks", response_model=List[VirtualNetworkInfo])
def api_list_networks(_user: dict = Depends(get_current_user)):
    try:
        return manager.list_networks()
    except Exception as exc:
        _handle_err(exc)


@app.post("/api/networks", response_model=VirtualNetworkInfo)
def api_create_network(req: VirtualNetworkCreateRequest, _user: dict = Depends(require_operator)):
    try:
        return manager.create_network(req)
    except Exception as exc:
        _handle_err(exc)


@app.post("/api/networks/{net_name}/action/{action}", response_model=VirtualNetworkInfo)
def api_network_action(net_name: str, action: str, _user: dict = Depends(require_operator)):
    try:
        return manager.network_action(net_name, action)
    except Exception as exc:
        _handle_err(exc)


@app.delete("/api/networks/{net_name}")
def api_delete_network(net_name: str, _user: dict = Depends(require_operator)):
    try:
        return manager.delete_network(net_name)
    except Exception as exc:
        _handle_err(exc)


# ---------------- Cluster Management ----------------
@app.get("/api/cluster/status", response_model=ClusterStatus)
def api_cluster_status(current_user: dict = Depends(get_current_user)):
    try:
        host_info = manager.get_host_info()
        return cluster_manager.get_status(host_info, include_token=(current_user["role"] == "admin"))
    except Exception as exc:
        _handle_err(exc)


@app.post("/api/cluster/create", response_model=ClusterStatus)
def api_cluster_create(req: ClusterCreateRequest, _admin: dict = Depends(require_admin)):
    try:
        cluster_manager.create_cluster(req)
        return cluster_manager.get_status(manager.get_host_info(), include_token=True)
    except Exception as exc:
        _handle_err(exc)


@app.post("/api/cluster/join", response_model=ClusterStatus)
def api_cluster_join(req: ClusterJoinRequest, _admin: dict = Depends(require_admin)):
    try:
        cluster_manager.join_cluster(req)
        return cluster_manager.get_status(manager.get_host_info(), include_token=True)
    except Exception as exc:
        _handle_err(exc)


@app.post("/api/cluster/nodes", response_model=ClusterStatus)
def api_cluster_add_node(req: ClusterAddNodeRequest, _admin: dict = Depends(require_admin)):
    try:
        cluster_manager.add_node_manual(req)
        return cluster_manager.get_status(manager.get_host_info(), include_token=True)
    except Exception as exc:
        _handle_err(exc)


@app.delete("/api/cluster/nodes/{node_id}", response_model=ClusterStatus)
def api_cluster_remove_node(node_id: str, _admin: dict = Depends(require_admin)):
    try:
        cluster_manager.remove_node(node_id)
        return cluster_manager.get_status(manager.get_host_info(), include_token=True)
    except Exception as exc:
        _handle_err(exc)


@app.post("/api/cluster/rotate-token")
def api_cluster_rotate_token(_admin: dict = Depends(require_admin)):
    try:
        new_token = cluster_manager.rotate_token()
        return {"join_token": new_token}
    except Exception as exc:
        _handle_err(exc)


@app.post("/api/cluster/leave")
def api_cluster_leave(_admin: dict = Depends(require_admin)):
    try:
        return cluster_manager.leave_cluster()
    except Exception as exc:
        _handle_err(exc)


@app.post("/api/cluster/migrate")
def api_cluster_migrate(req: ClusterMigrateRequest, _user: dict = Depends(require_operator)):
    try:
        return cluster_manager.migrate_vm(req, manager)
    except Exception as exc:
        _handle_err(exc)


# Inter-node endpoints authenticated by X-Cluster-Token
@app.post("/api/cluster/register-node")
def api_cluster_register_node(
    req: ClusterPeerRegisterRequest,
    x_cluster_token: Optional[str] = Header(default=None),
):
    if not cluster_manager.verify_cluster_token(x_cluster_token):
        raise HTTPException(status_code=401, detail="Cluster Join Token tidak valid")
    try:
        return cluster_manager.register_peer_node(req)
    except Exception as exc:
        _handle_err(exc)


@app.get("/api/cluster/node-metrics")
def api_cluster_node_metrics(x_cluster_token: Optional[str] = Header(default=None)):
    if not cluster_manager.verify_cluster_token(x_cluster_token):
        raise HTTPException(status_code=401, detail="Cluster Token tidak valid")
    try:
        info = manager.get_host_info()
        return info.model_dump()
    except Exception as exc:
        _handle_err(exc)


# ---------------- WebSocket Consoles (JWT Protected) ----------------
@app.websocket("/ws/vnc/{name}")
async def ws_vnc_console(websocket: WebSocket, name: str):
    if verify_ws_token(websocket) is None:
        await websocket.accept()
        await websocket.close(code=4401, reason="Unauthorized")
        return

    try:
        host, port = manager.get_vnc_target(name)
    except Exception as exc:
        await websocket.accept()
        await websocket.close(code=1011, reason=str(exc))
        return

    if host == "demo":
        await websocket.accept()
        await websocket.close(code=4000, reason="DEMO_MODE_VNC")
        return

    await proxy_vnc_websocket(websocket, host, port)


@app.websocket("/ws/serial/{name}")
async def ws_serial_console(websocket: WebSocket, name: str):
    if verify_ws_token(websocket) is None:
        await websocket.accept()
        await websocket.close(code=4401, reason="Unauthorized")
        return

    try:
        vm = manager.get_vm(name)
        if vm.state != "running":
            await websocket.accept()
            await websocket.send_text(f"\r\n[ERROR] VM '{name}' tidak sedang berjalan.\r\n")
            await websocket.close()
            return
    except Exception as exc:
        await websocket.accept()
        await websocket.send_text(f"\r\n[ERROR] {exc}\r\n")
        await websocket.close()
        return

    await proxy_serial_websocket(
        websocket=websocket,
        vm_name=name,
        is_demo=(manager.mode == "demo"),
        vm_detail=vm,
    )


# ---------------- Static Frontend ----------------
SYSTEM_NOVNC_DIR = Path("/usr/share/novnc")
LOCAL_NOVNC_DIR = STATIC_DIR / "vendor" / "novnc"
if not LOCAL_NOVNC_DIR.exists() and SYSTEM_NOVNC_DIR.is_dir():
    app.mount("/static/vendor/novnc", StaticFiles(directory=str(SYSTEM_NOVNC_DIR)), name="novnc")

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def serve_index():
    return FileResponse(str(STATIC_DIR / "index.html"))
