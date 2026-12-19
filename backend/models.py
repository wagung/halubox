import re
from typing import List, Optional, Literal
from pydantic import BaseModel, Field, field_validator


class CpuConfig(BaseModel):
    vcpus: int = Field(ge=1, le=256)
    max_vcpus: int = Field(ge=1, le=256)
    sockets: int = Field(default=1, ge=1, le=16)
    cores: int = Field(default=2, ge=1, le=128)
    threads: int = Field(default=1, ge=1, le=4)
    mode: Literal["host-passthrough", "host-model", "custom"] = "host-passthrough"


class MemoryConfig(BaseModel):
    memory_mb: int = Field(ge=128, le=1048576)
    max_memory_mb: int = Field(ge=128, le=1048576)
    ballooning: bool = True
    hugepages: bool = False


class DiskDevice(BaseModel):
    target: str  # e.g. vda, sda, hdc
    device: Literal["disk", "cdrom"] = "disk"
    source: Optional[str] = None
    bus: Literal["virtio", "scsi", "sata", "ide"] = "virtio"
    format: Literal["qcow2", "raw", "iso"] = "qcow2"
    cache: Literal["none", "writeback", "writethrough", "default"] = "none"
    size_gb: Optional[float] = None
    readonly: bool = False


class DiskAttachRequest(BaseModel):
    device: Literal["disk", "cdrom"] = "disk"
    pool: str = "default"
    volume_name: Optional[str] = None
    source_path: Optional[str] = None
    size_gb: float = Field(default=20.0, ge=0.5, le=16384)
    bus: Literal["virtio", "scsi", "sata", "ide"] = "virtio"
    format: Literal["qcow2", "raw"] = "qcow2"
    cache: Literal["none", "writeback", "writethrough", "default"] = "none"


class DiskResizeRequest(BaseModel):
    new_size_gb: float = Field(ge=1.0, le=16384)


class IsoMountRequest(BaseModel):
    target: str = "sda"
    iso_path: Optional[str] = None  # None or empty to eject


class NetworkInterface(BaseModel):
    mac: str
    type: Literal["network", "bridge", "direct"] = "network"
    source: str  # e.g. "default" or "br0"
    model: Literal["virtio", "e1000e", "e1000", "e1000-82545em", "vmxnet3", "rtl8139"] = "virtio"
    link_state: Literal["up", "down"] = "up"
    ip_address: Optional[str] = None


class NicAttachRequest(BaseModel):
    type: Literal["network", "bridge"] = "network"
    source: str = "default"
    model: Literal["virtio", "e1000e", "e1000", "e1000-82545em", "vmxnet3", "rtl8139"] = "virtio"
    mac: Optional[str] = None


class NicUpdateRequest(BaseModel):
    source: Optional[str] = None
    model: Optional[Literal["virtio", "e1000e", "e1000", "e1000-82545em", "vmxnet3", "rtl8139"]] = None
    link_state: Optional[Literal["up", "down"]] = None


class GraphicsInfo(BaseModel):
    type: str = "vnc"
    listen: str = "127.0.0.1"
    port: Optional[int] = None
    websocket_path: Optional[str] = None


class VmSummary(BaseModel):
    name: str
    uuid: str
    state: Literal["running", "paused", "shutoff", "crashed", "pmsuspended", "unknown"]
    vcpus: int
    memory_mb: int
    cpu_usage_pct: float = 0.0
    memory_used_mb: int = 0
    vnc_port: Optional[int] = None
    ip_address: Optional[str] = None
    autostart: bool = False
    os_hint: str = "Linux"


class VmDetail(BaseModel):
    name: str
    uuid: str
    state: Literal["running", "paused", "shutoff", "crashed", "pmsuspended", "unknown"]
    autostart: bool = False
    os_hint: str = "Linux"
    domain_type: Literal["kvm", "qemu"] = "kvm"
    arch: Literal["x86_64", "aarch64"] = "x86_64"
    firmware: Literal["bios", "uefi"] = "bios"
    hyperv_enabled: bool = False
    tpm_enabled: bool = False
    video_model: str = "virtio"
    cpu: CpuConfig
    memory: MemoryConfig
    disks: List[DiskDevice] = []
    networks: List[NetworkInterface] = []
    graphics: GraphicsInfo = GraphicsInfo()
    cpu_usage_pct: float = 0.0
    memory_used_mb: int = 0
    uptime_seconds: int = 0


class VmCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=64)

    @field_validator("name")
    @classmethod
    def validate_vm_name(cls, v: str) -> str:
        cleaned = re.sub(r"\s+", " ", v.strip())
        if len(cleaned) < 2:
            raise ValueError("Nama VM minimal 2 karakter")
        if not re.match(r"^[a-zA-Z0-9][a-zA-Z0-9._ -]*$", cleaned):
            raise ValueError("Nama VM hanya boleh berisi huruf, angka, spasi, titik (.), garis bawah (_), dan tanda hubung (-)")
        return cleaned
    os_type: Literal["linux", "windows11", "windows10", "osx_x86", "osx_arm"] = "linux"
    domain_type: Literal["kvm", "qemu"] = "kvm"
    arch: Literal["x86_64", "aarch64"] = "x86_64"
    vcpus: int = Field(default=2, ge=1, le=128)
    memory_mb: int = Field(default=2048, ge=256, le=524288)
    disk_size_gb: float = Field(default=20.0, ge=1.0, le=16384)
    disk_format: Literal["qcow2", "raw"] = "qcow2"
    disk_bus: Literal["virtio", "scsi", "sata"] = "virtio"
    storage_pool: str = "default"
    iso_path: Optional[str] = None
    virtio_iso_path: Optional[str] = None
    opencore_image_path: Optional[str] = None
    network_type: Literal["network", "bridge"] = "network"
    network_source: str = "default"
    nic_model: Literal["virtio", "e1000e", "e1000", "e1000-82545em", "vmxnet3", "rtl8139"] = "virtio"
    cpu_mode: Literal["host-passthrough", "host-model", "custom"] = "host-passthrough"
    firmware: Literal["bios", "uefi"] = "bios"
    secure_boot: bool = False
    enable_tpm: bool = False
    enable_hyperv: bool = False
    video_model: Literal["virtio", "qxl", "vga", "ramfb"] = "virtio"
    os_hint: str = "Ubuntu / Debian Linux"
    autostart: bool = False
    start_after_create: bool = True


class WindowsOptimizeRequest(BaseModel):
    enable_hyperv: bool = True
    enable_tpm: bool = False
    video_model: Literal["qxl", "vga", "virtio"] = "qxl"
    clock_localtime: bool = True


class StorageVolume(BaseModel):
    name: str
    path: str
    format: str
    capacity_gb: float
    allocation_gb: float


class StoragePoolInfo(BaseModel):
    name: str
    state: Literal["active", "inactive"]
    autostart: bool
    path: str
    capacity_gb: float
    allocation_gb: float
    available_gb: float
    volumes: List[StorageVolume] = []


class VolumeCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    size_gb: float = Field(ge=0.5, le=16384)
    format: Literal["qcow2", "raw"] = "qcow2"


class StoragePoolCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9._-]+$")
    path: str = Field(min_length=2, max_length=512)
    autostart: bool = True


class VirtualNetworkInfo(BaseModel):
    name: str
    uuid: str
    active: bool
    autostart: bool
    bridge: Optional[str] = None
    forward_mode: str = "nat"
    subnet: Optional[str] = None
    dhcp_start: Optional[str] = None
    dhcp_end: Optional[str] = None


class VirtualNetworkCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9._-]+$")
    bridge: str = Field(default="virbr1", min_length=2, max_length=32)
    forward_mode: Literal["nat", "route", "isolated"] = "nat"
    ip_address: str = "192.168.150.1"
    netmask: str = "255.255.255.0"
    dhcp_enabled: bool = True
    dhcp_start: str = "192.168.150.10"
    dhcp_end: str = "192.168.150.254"
    autostart: bool = True


class HostInfo(BaseModel):
    mode: Literal["libvirt", "demo"]
    libvirt_uri: str = "qemu:///system"
    libvirt_error: Optional[str] = None
    hostname: str
    hypervisor: str
    cpu_model: str
    cpu_cores: int
    cpu_threads: int
    cpu_usage_pct: float
    memory_total_mb: int
    memory_used_mb: int
    memory_free_mb: int
    uptime_seconds: int
    vms_total: int
    vms_running: int
    vms_paused: int
    vms_shutoff: int


# ---------------- Auth & Users ----------------
class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class UserInfo(BaseModel):
    username: str
    role: Literal["admin", "operator", "viewer"]
    full_name: str
    created_at: int
    active: bool = True


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserInfo


class UserCreateRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9._-]+$")
    password: str = Field(min_length=6, max_length=128)
    role: Literal["admin", "operator", "viewer"] = "operator"
    full_name: str = ""


class UserUpdateRequest(BaseModel):
    role: Optional[Literal["admin", "operator", "viewer"]] = None
    full_name: Optional[str] = None
    password: Optional[str] = Field(default=None, min_length=6, max_length=128)
    active: Optional[bool] = None


class ChangePasswordRequest(BaseModel):
    old_password: str = Field(min_length=1)
    new_password: str = Field(min_length=6, max_length=128)


# ---------------- VM Snapshots ----------------
class SnapshotInfo(BaseModel):
    name: str
    description: str = ""
    state: str = "shutoff"
    created_at: int = 0
    is_current: bool = False


class SnapshotCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9._-]+$")
    description: str = ""


# ---------------- ISO Upload ----------------
class IsoUploadResponse(BaseModel):
    pool: str
    filename: str
    path: str
    size_mb: float


# ---------------- Cluster ----------------
class ClusterCreateRequest(BaseModel):
    cluster_name: str = Field(min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9._-]+$")
    node_name: str = Field(min_length=2, max_length=64)
    advertise_url: str = Field(min_length=7, max_length=256)
    ssh_host: Optional[str] = None


class ClusterJoinRequest(BaseModel):
    primary_url: str = Field(min_length=7, max_length=256)
    join_token: str = Field(min_length=8, max_length=256)
    node_name: str = Field(min_length=2, max_length=64)
    advertise_url: str = Field(min_length=7, max_length=256)
    ssh_host: Optional[str] = None


class ClusterAddNodeRequest(BaseModel):
    name: str = Field(min_length=2, max_length=64)
    url: str = Field(min_length=7, max_length=256)
    ssh_host: Optional[str] = None
    role: Literal["worker", "primary"] = "worker"
    simulated: bool = False


class ClusterPeerRegisterRequest(BaseModel):
    node_id: str
    name: str
    url: str
    ssh_host: Optional[str] = None


class ClusterMigrateRequest(BaseModel):
    vm_name: str = Field(min_length=1, max_length=64)
    target_node_id: str = Field(min_length=1, max_length=64)
    live: bool = True
    copy_storage: bool = False
    ssh_user: str = "root"


class ClusterNodeInfo(BaseModel):
    node_id: str
    name: str
    url: str
    ssh_host: Optional[str] = None
    role: Literal["primary", "worker"] = "worker"
    is_local: bool = False
    status: Literal["online", "offline"] = "online"
    hypervisor: str = "-"
    cpu_cores: int = 0
    cpu_usage_pct: float = 0.0
    memory_total_mb: int = 0
    memory_used_mb: int = 0
    vms_total: int = 0
    vms_running: int = 0
    last_seen: int = 0
    error: Optional[str] = None


class ClusterStatus(BaseModel):
    enabled: bool = False
    cluster_name: Optional[str] = None
    role: Literal["standalone", "primary", "worker"] = "standalone"
    local_node_id: Optional[str] = None
    primary_url: Optional[str] = None
    join_token: Optional[str] = None
    created_at: int = 0
    nodes_total: int = 0
    nodes_online: int = 0
    total_cpu_cores: int = 0
    total_memory_mb: int = 0
    used_memory_mb: int = 0
    total_vms: int = 0
    running_vms: int = 0
    nodes: List[ClusterNodeInfo] = []

