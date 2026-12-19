import os
import random
import re
import time
import uuid
from typing import Dict, List, Optional, Tuple

from .models import (
    CpuConfig,
    DiskAttachRequest,
    DiskDevice,
    DiskResizeRequest,
    GraphicsInfo,
    HostInfo,
    IsoMountRequest,
    MemoryConfig,
    NetworkInterface,
    NicAttachRequest,
    NicUpdateRequest,
    SnapshotCreateRequest,
    SnapshotInfo,
    StoragePoolCreateRequest,
    StoragePoolInfo,
    StorageVolume,
    VirtualNetworkCreateRequest,
    VirtualNetworkInfo,
    VmCreateRequest,
    VmDetail,
    VmSummary,
    VolumeCreateRequest,
    WindowsOptimizeRequest,
)
from .ova_importer import extract_and_convert_ova


def _gen_mac() -> str:
    return "52:54:00:%02x:%02x:%02x" % (
        random.randint(0x10, 0xFE),
        random.randint(0x10, 0xFE),
        random.randint(0x10, 0xFE),
    )


class MockKvmManager:
    """In-memory KVM simulator for Demo Mode when libvirt/KVM is unavailable."""

    def __init__(self, libvirt_uri: str = "qemu:///system", libvirt_error: Optional[str] = None):
        self.mode = "demo"
        self.libvirt_uri = libvirt_uri
        self.libvirt_error = libvirt_error
        self.start_time = time.time() - 86400 * 4 - 7320
        self._next_vnc = 5903

        self.pools: Dict[str, StoragePoolInfo] = {
            "default": StoragePoolInfo(
                name="default",
                state="active",
                autostart=True,
                path="/var/lib/libvirt/images",
                capacity_gb=500.0,
                allocation_gb=142.5,
                available_gb=357.5,
                volumes=[
                    StorageVolume(
                        name="ubuntu-24-server.qcow2",
                        path="/var/lib/libvirt/images/ubuntu-24-server.qcow2",
                        format="qcow2",
                        capacity_gb=40.0,
                        allocation_gb=14.2,
                    ),
                    StorageVolume(
                        name="debian-12-db.qcow2",
                        path="/var/lib/libvirt/images/debian-12-db.qcow2",
                        format="qcow2",
                        capacity_gb=80.0,
                        allocation_gb=32.8,
                    ),
                    StorageVolume(
                        name="alpine-router.qcow2",
                        path="/var/lib/libvirt/images/alpine-router.qcow2",
                        format="qcow2",
                        capacity_gb=8.0,
                        allocation_gb=1.1,
                    ),
                ],
            ),
            "iso-images": StoragePoolInfo(
                name="iso-images",
                state="active",
                autostart=True,
                path="/var/lib/libvirt/iso",
                capacity_gb=100.0,
                allocation_gb=8.4,
                available_gb=91.6,
                volumes=[
                    StorageVolume(
                        name="ubuntu-24.04.1-live-server-amd64.iso",
                        path="/var/lib/libvirt/iso/ubuntu-24.04.1-live-server-amd64.iso",
                        format="iso",
                        capacity_gb=2.6,
                        allocation_gb=2.6,
                    ),
                    StorageVolume(
                        name="debian-12.7.0-amd64-netinst.iso",
                        path="/var/lib/libvirt/iso/debian-12.7.0-amd64-netinst.iso",
                        format="iso",
                        capacity_gb=0.65,
                        allocation_gb=0.65,
                    ),
                    StorageVolume(
                        name="alpine-virt-3.20.3-x86_64.iso",
                        path="/var/lib/libvirt/iso/alpine-virt-3.20.3-x86_64.iso",
                        format="iso",
                        capacity_gb=0.06,
                        allocation_gb=0.06,
                    ),
                ],
            ),
        }

        self.networks: Dict[str, VirtualNetworkInfo] = {
            "default": VirtualNetworkInfo(
                name="default",
                uuid=str(uuid.uuid4()),
                active=True,
                autostart=True,
                bridge="virbr0",
                forward_mode="nat",
                subnet="192.168.122.1/255.255.255.0",
                dhcp_start="192.168.122.2",
                dhcp_end="192.168.122.254",
            ),
            "lab-isolated": VirtualNetworkInfo(
                name="lab-isolated",
                uuid=str(uuid.uuid4()),
                active=True,
                autostart=False,
                bridge="virbr1",
                forward_mode="isolated",
                subnet="10.10.20.1/255.255.255.0",
                dhcp_start="10.10.20.10",
                dhcp_end="10.10.20.200",
            ),
        }

        self.vms: Dict[str, VmDetail] = {
            "ubuntu-24-server": VmDetail(
                name="ubuntu-24-server",
                uuid=str(uuid.uuid4()),
                state="running",
                autostart=True,
                os_hint="Ubuntu 24.04 LTS Server",
                cpu=CpuConfig(vcpus=4, max_vcpus=8, sockets=1, cores=4, threads=1, mode="host-passthrough"),
                memory=MemoryConfig(memory_mb=4096, max_memory_mb=8192, ballooning=True, hugepages=False),
                disks=[
                    DiskDevice(
                        target="vda",
                        device="disk",
                        source="/var/lib/libvirt/images/ubuntu-24-server.qcow2",
                        bus="virtio",
                        format="qcow2",
                        cache="none",
                        size_gb=40.0,
                        readonly=False,
                    ),
                    DiskDevice(
                        target="sda",
                        device="cdrom",
                        source="/var/lib/libvirt/iso/ubuntu-24.04.1-live-server-amd64.iso",
                        bus="sata",
                        format="iso",
                        cache="default",
                        size_gb=2.6,
                        readonly=True,
                    ),
                ],
                networks=[
                    NetworkInterface(
                        mac="52:54:00:ab:12:34",
                        type="network",
                        source="default",
                        model="virtio",
                        link_state="up",
                        ip_address="192.168.122.41",
                    )
                ],
                graphics=GraphicsInfo(type="vnc", listen="127.0.0.1", port=5900, websocket_path="/ws/vnc/ubuntu-24-server"),
                cpu_usage_pct=18.4,
                memory_used_mb=2410,
                uptime_seconds=18420,
            ),
            "debian-12-db": VmDetail(
                name="debian-12-db",
                uuid=str(uuid.uuid4()),
                state="running",
                autostart=True,
                os_hint="Debian 12 Bookworm (PostgreSQL)",
                cpu=CpuConfig(vcpus=2, max_vcpus=4, sockets=1, cores=2, threads=1, mode="host-model"),
                memory=MemoryConfig(memory_mb=2048, max_memory_mb=4096, ballooning=True, hugepages=False),
                disks=[
                    DiskDevice(
                        target="vda",
                        device="disk",
                        source="/var/lib/libvirt/images/debian-12-db.qcow2",
                        bus="virtio",
                        format="qcow2",
                        cache="writeback",
                        size_gb=80.0,
                        readonly=False,
                    ),
                    DiskDevice(
                        target="sda",
                        device="cdrom",
                        source=None,
                        bus="sata",
                        format="iso",
                        cache="default",
                        size_gb=None,
                        readonly=True,
                    ),
                ],
                networks=[
                    NetworkInterface(
                        mac="52:54:00:cd:56:78",
                        type="network",
                        source="default",
                        model="virtio",
                        link_state="up",
                        ip_address="192.168.122.52",
                    ),
                    NetworkInterface(
                        mac="52:54:00:cd:56:79",
                        type="network",
                        source="lab-isolated",
                        model="virtio",
                        link_state="up",
                        ip_address="10.10.20.15",
                    ),
                ],
                graphics=GraphicsInfo(type="vnc", listen="127.0.0.1", port=5901, websocket_path="/ws/vnc/debian-12-db"),
                cpu_usage_pct=9.2,
                memory_used_mb=1320,
                uptime_seconds=54120,
            ),
            "alpine-router": VmDetail(
                name="alpine-router",
                uuid=str(uuid.uuid4()),
                state="shutoff",
                autostart=False,
                os_hint="Alpine Linux 3.20",
                cpu=CpuConfig(vcpus=1, max_vcpus=2, sockets=1, cores=1, threads=1, mode="host-passthrough"),
                memory=MemoryConfig(memory_mb=512, max_memory_mb=1024, ballooning=True, hugepages=False),
                disks=[
                    DiskDevice(
                        target="vda",
                        device="disk",
                        source="/var/lib/libvirt/images/alpine-router.qcow2",
                        bus="virtio",
                        format="qcow2",
                        cache="none",
                        size_gb=8.0,
                        readonly=False,
                    )
                ],
                networks=[
                    NetworkInterface(
                        mac="52:54:00:ef:90:12",
                        type="network",
                        source="default",
                        model="virtio",
                        link_state="up",
                        ip_address=None,
                    )
                ],
                graphics=GraphicsInfo(type="vnc", listen="127.0.0.1", port=None, websocket_path=None),
                cpu_usage_pct=0.0,
                memory_used_mb=0,
                uptime_seconds=0,
            ),
        }

        self.snapshots: Dict[str, List[SnapshotInfo]] = {
            "ubuntu-24-server": [
                SnapshotInfo(
                    name="fresh-install",
                    description="Snapshot awal setelah instalasi Ubuntu 24.04 & update kernel",
                    state="shutoff",
                    created_at=int(time.time()) - 86400 * 2,
                    is_current=False,
                ),
                SnapshotInfo(
                    name="pre-nginx-upgrade",
                    description="Backup sebelum konfigurasi reverse proxy Nginx",
                    state="running",
                    created_at=int(time.time()) - 3600 * 6,
                    is_current=True,
                ),
            ],
            "debian-12-db": [
                SnapshotInfo(
                    name="pg16-clean",
                    description="PostgreSQL 16 terpasang sebelum import database",
                    state="running",
                    created_at=int(time.time()) - 86400,
                    is_current=True,
                )
            ],
        }

    # ---------------- Host ----------------
    def get_host_info(self) -> HostInfo:
        running = sum(1 for v in self.vms.values() if v.state == "running")
        paused = sum(1 for v in self.vms.values() if v.state == "paused")
        shutoff = sum(1 for v in self.vms.values() if v.state not in ("running", "paused"))
        used_ram = 2240 + sum(v.memory_used_mb for v in self.vms.values() if v.state == "running")
        total_ram = 32768
        cpu_pct = round(min(95.0, 6.5 + running * 7.8 + random.uniform(-1.5, 2.5)), 1)
        return HostInfo(
            mode="demo",
            libvirt_uri=self.libvirt_uri,
            libvirt_error=self.libvirt_error,
            hostname="kvm-node-01 (Demo Mode)",
            hypervisor="QEMU/KVM 8.2.2 (Simulated)",
            cpu_model="AMD EPYC 7313P 16-Core Processor",
            cpu_cores=16,
            cpu_threads=32,
            cpu_usage_pct=max(1.0, cpu_pct),
            memory_total_mb=total_ram,
            memory_used_mb=min(total_ram - 512, used_ram),
            memory_free_mb=max(512, total_ram - used_ram),
            uptime_seconds=int(time.time() - self.start_time),
            vms_total=len(self.vms),
            vms_running=running,
            vms_paused=paused,
            vms_shutoff=shutoff,
        )

    # ---------------- VMs ----------------
    def list_vms(self) -> List[VmSummary]:
        out: List[VmSummary] = []
        for vm in self.vms.values():
            if vm.state == "running":
                vm.cpu_usage_pct = round(max(0.5, min(98.0, vm.cpu_usage_pct + random.uniform(-2.0, 2.0))), 1)
            else:
                vm.cpu_usage_pct = 0.0
            first_ip = next((n.ip_address for n in vm.networks if n.ip_address), None)
            out.append(
                VmSummary(
                    name=vm.name,
                    uuid=vm.uuid,
                    state=vm.state,
                    vcpus=vm.cpu.vcpus,
                    memory_mb=vm.memory.memory_mb,
                    cpu_usage_pct=vm.cpu_usage_pct,
                    memory_used_mb=vm.memory_used_mb,
                    vnc_port=vm.graphics.port,
                    ip_address=first_ip,
                    autostart=vm.autostart,
                    os_hint=vm.os_hint,
                )
            )
        out.sort(key=lambda x: x.name.lower())
        return out

    def get_vm(self, name: str) -> VmDetail:
        if name not in self.vms:
            raise KeyError(f"VM '{name}' tidak ditemukan")
        return self.vms[name]

    def get_vnc_target(self, name: str) -> Tuple[str, int]:
        vm = self.get_vm(name)
        if vm.state != "running" or vm.graphics.port is None:
            raise RuntimeError(f"VM '{name}' tidak sedang berjalan")
        return "demo", vm.graphics.port

    def get_vm_xml(self, name: str) -> str:
        vm = self.get_vm(name)
        disks_xml = "\n".join(
            f"""    <disk type='file' device='{d.device}'>
      <driver name='qemu' type='{'raw' if d.device == 'cdrom' else d.format}' cache='{d.cache}'/>
      {f"<source file='{d.source}'/>" if d.source else "<!-- empty -->"}
      <target dev='{d.target}' bus='{d.bus}'/>
      {'<readonly/>' if d.readonly else ''}
    </disk>"""
            for d in vm.disks
        )
        nics_xml = "\n".join(
            f"""    <interface type='{n.type}'>
      <mac address='{n.mac}'/>
      <source {'bridge' if n.type == 'bridge' else 'network'}='{n.source}'/>
      <model type='{n.model}'/>
      <link state='{n.link_state}'/>
    </interface>"""
            for n in vm.networks
        )
        return f"""<domain type='kvm'>
  <name>{vm.name}</name>
  <uuid>{vm.uuid}</uuid>
  <title>{vm.os_hint}</title>
  <memory unit='MiB'>{vm.memory.max_memory_mb}</memory>
  <currentMemory unit='MiB'>{vm.memory.memory_mb}</currentMemory>
  <vcpu placement='static' current='{vm.cpu.vcpus}'>{vm.cpu.max_vcpus}</vcpu>
  <cpu mode='{vm.cpu.mode}'>
    <topology sockets='{vm.cpu.sockets}' cores='{vm.cpu.cores}' threads='{vm.cpu.threads}'/>
  </cpu>
  <os>
    <type arch='x86_64' machine='q35'>hvm</type>
    <boot dev='hd'/>
  </os>
  <devices>
{disks_xml}
{nics_xml}
    <serial type='pty'><target port='0'/></serial>
    <console type='pty'><target type='serial' port='0'/></console>
    <graphics type='vnc' port='{vm.graphics.port or -1}' autoport='yes' listen='{vm.graphics.listen}'/>
    <video><model type='virtio' heads='1'/></video>
    <memballoon model='{'virtio' if vm.memory.ballooning else 'none'}'/>
  </devices>
</domain>"""

    def update_vm_xml(self, name: str, xml_content: str) -> VmDetail:
        # In demo mode, validate XML syntax and return current VM
        import xml.etree.ElementTree as ET
        ET.fromstring(xml_content)
        return self.get_vm(name)

    def vm_action(self, name: str, action: str) -> VmDetail:
        vm = self.get_vm(name)
        if action == "start":
            vm.state = "running"
            if vm.graphics.port is None:
                vm.graphics.port = self._next_vnc
                self._next_vnc += 1
            vm.graphics.websocket_path = f"/ws/vnc/{vm.name}"
            vm.cpu_usage_pct = round(random.uniform(5.0, 22.0), 1)
            vm.memory_used_mb = int(vm.memory.memory_mb * 0.55)
            for idx, nic in enumerate(vm.networks):
                if not nic.ip_address and nic.link_state == "up":
                    nic.ip_address = f"192.168.122.{random.randint(60, 220) + idx}"
        elif action in ("shutdown", "force_off"):
            vm.state = "shutoff"
            vm.graphics.port = None
            vm.graphics.websocket_path = None
            vm.cpu_usage_pct = 0.0
            vm.memory_used_mb = 0
        elif action == "reboot":
            if vm.state == "running":
                vm.uptime_seconds = 1
                vm.cpu_usage_pct = 35.0
        elif action == "pause":
            if vm.state == "running":
                vm.state = "paused"
                vm.cpu_usage_pct = 0.0
        elif action == "resume":
            if vm.state == "paused":
                vm.state = "running"
                vm.cpu_usage_pct = 12.0
        elif action == "autostart_on":
            vm.autostart = True
        elif action == "autostart_off":
            vm.autostart = False
        else:
            raise ValueError(f"Aksi tidak dikenal: {action}")
        return vm

    def create_vm(self, req: VmCreateRequest) -> VmDetail:
        if req.name in self.vms:
            raise ValueError(f"VM dengan nama '{req.name}' sudah ada")
        pool = self.pools.get(req.storage_pool)
        pool_path = pool.path if pool else "/var/lib/libvirt/images"
        ext = "qcow2" if req.disk_format == "qcow2" else "img"
        safe_stem = re.sub(r"[^a-zA-Z0-9._-]+", "_", req.name.strip()).strip("_") or "vm"
        vol_name = f"{safe_stem}.{ext}"
        disk_path = f"{pool_path}/{vol_name}"

        if pool:
            pool.volumes.append(
                StorageVolume(
                    name=vol_name,
                    path=disk_path,
                    format=req.disk_format,
                    capacity_gb=req.disk_size_gb,
                    allocation_gb=round(min(req.disk_size_gb, 0.2), 2),
                )
            )

        disks = [
            DiskDevice(
                target="vda" if req.disk_bus == "virtio" else "sda",
                device="disk",
                source=disk_path,
                bus=req.disk_bus,
                format=req.disk_format,
                cache="writeback" if req.os_type.startswith("windows") else "none",
                size_gb=req.disk_size_gb,
                readonly=False,
            ),
            DiskDevice(
                target="sdb" if req.disk_bus != "virtio" else "sda",
                device="cdrom",
                source=req.iso_path or None,
                bus="sata",
                format="iso",
                cache="default",
                size_gb=2.0 if req.iso_path else None,
                readonly=True,
            ),
        ]
        if req.virtio_iso_path:
            disks.append(
                DiskDevice(
                    target="sdc" if req.disk_bus != "virtio" else "sdb",
                    device="cdrom",
                    source=req.virtio_iso_path,
                    bus="sata",
                    format="iso",
                    cache="default",
                    size_gb=0.7,
                    readonly=True,
                )
            )

        port = None
        ws_path = None
        state = "shutoff"
        ip_addr = None
        if req.start_after_create:
            state = "running"
            port = self._next_vnc
            self._next_vnc += 1
            ws_path = f"/ws/vnc/{req.name}"
            ip_addr = f"192.168.122.{random.randint(70, 240)}"

        is_win = req.os_type in ("windows11", "windows10")
        is_osx_x86 = req.os_type == "osx_x86"
        is_osx_arm = req.os_type == "osx_arm"
        is_osx = is_osx_x86 or is_osx_arm
        arch = "aarch64" if (is_osx_arm or req.arch == "aarch64") else "x86_64"
        domain_type = "qemu" if (is_osx or req.domain_type == "qemu" or arch == "aarch64") else "kvm"

        if req.opencore_image_path:
            disks.append(
                DiskDevice(
                    target="sdd" if arch == "aarch64" else "sdc",
                    device="disk",
                    source=req.opencore_image_path,
                    bus="scsi" if arch == "aarch64" else "sata",
                    format="qcow2" if req.opencore_image_path.lower().endswith(".qcow2") else "raw",
                    cache="writeback",
                    size_gb=0.2,
                    readonly=False,
                )
            )

        vm = VmDetail(
            name=req.name,
            uuid=str(uuid.uuid4()),
            state=state,  # type: ignore
            autostart=req.autostart,
            os_hint=req.os_hint,
            domain_type=domain_type,  # type: ignore
            arch=arch,  # type: ignore
            firmware="uefi" if (req.firmware == "uefi" or req.os_type == "windows11" or is_osx or arch == "aarch64") else "bios",
            hyperv_enabled=(req.enable_hyperv or is_win) and (not is_osx) and (arch != "aarch64"),
            tpm_enabled=(req.enable_tpm or req.os_type == "windows11") and (not is_osx),
            video_model="ramfb" if arch == "aarch64" else ("vga" if is_osx_x86 else ("qxl" if (is_win and req.video_model == "virtio") else req.video_model)),
            cpu=CpuConfig(
                vcpus=req.vcpus,
                max_vcpus=max(req.vcpus, req.vcpus * 2),
                sockets=1,
                cores=req.vcpus,
                threads=1,
                mode=req.cpu_mode,
            ),
            memory=MemoryConfig(
                memory_mb=req.memory_mb,
                max_memory_mb=max(req.memory_mb, req.memory_mb * 2),
                ballooning=True,
                hugepages=False,
            ),
            disks=disks,
            networks=[
                NetworkInterface(
                    mac=_gen_mac(),
                    type=req.network_type,
                    source=req.network_source,
                    model=req.nic_model,
                    link_state="up",
                    ip_address=ip_addr,
                )
            ],
            graphics=GraphicsInfo(type="vnc", listen="127.0.0.1", port=port, websocket_path=ws_path),
            cpu_usage_pct=11.0 if state == "running" else 0.0,
            memory_used_mb=int(req.memory_mb * 0.45) if state == "running" else 0,
            uptime_seconds=5 if state == "running" else 0,
        )
        self.vms[req.name] = vm
        return vm

    def import_ova(
        self,
        ova_path: str,
        name: Optional[str] = None,
        storage_pool: str = "default",
        disk_bus: str = "sata",
        nic_model: str = "e1000e",
        network_type: str = "network",
        network_source: str = "default",
        vcpus: Optional[int] = None,
        memory_mb: Optional[int] = None,
        firmware: str = "bios",
        os_type: str = "linux",
        start_after_import: bool = False,
    ) -> VmDetail:
        pool = self.pools.get(storage_pool)
        pool_path = pool.path if pool else "/var/lib/libvirt/images"

        try:
            meta, converted = extract_and_convert_ova(
                ova_path=ova_path,
                pool_path=pool_path,
                override_name=name,
                convert_disks=False,
            )
        except Exception:
            fallback_name = (name or "").strip() or os.path.splitext(os.path.basename(ova_path))[0] or "imported-ova"
            safe_stem = re.sub(r"[^a-zA-Z0-9._-]+", "_", fallback_name).strip("_") or "imported-ova"
            from .ova_importer import OvfMetadata
            meta = OvfMetadata(name=fallback_name, os_hint="Imported OVA (Demo)", vcpus=vcpus or 2, memory_mb=memory_mb or 2048)
            converted = [f"{pool_path}/{safe_stem}.qcow2"]

        final_name = meta.name
        if final_name in self.vms:
            raise ValueError(f"VM dengan nama '{final_name}' sudah ada")

        final_vcpus = vcpus or meta.vcpus or 2
        final_mem = memory_mb or meta.memory_mb or 2048
        disks: List[DiskDevice] = []
        prefix = {"virtio": "vd", "scsi": "sd", "sata": "sd", "ide": "hd"}.get(disk_bus, "sd")
        for idx, dpath in enumerate(converted):
            vname = os.path.basename(dpath)
            if pool:
                pool.volumes.append(
                    StorageVolume(name=vname, path=dpath, format="qcow2", capacity_gb=30.0, allocation_gb=4.2)
                )
            disks.append(
                DiskDevice(
                    target=f"{prefix}{chr(ord('a') + idx)}",
                    device="disk",
                    source=dpath,
                    bus=disk_bus,  # type: ignore
                    format="qcow2",
                    cache="writeback",
                    size_gb=30.0,
                    readonly=False,
                )
            )

        state = "running" if start_after_import else "shutoff"
        port = None
        ws_path = None
        ip_addr = None
        if start_after_import:
            port = self._next_vnc
            self._next_vnc += 1
            ws_path = f"/ws/vnc/{final_name}"
            ip_addr = f"192.168.122.{random.randint(90, 240)}"

        vm = VmDetail(
            name=final_name,
            uuid=str(uuid.uuid4()),
            state=state,  # type: ignore
            autostart=False,
            os_hint=f"{meta.os_hint} (Imported OVA)",
            firmware="uefi" if (firmware == "uefi" or os_type == "windows11") else "bios",
            hyperv_enabled=(os_type in ("windows10", "windows11")),
            tpm_enabled=(os_type == "windows11"),
            video_model="qxl" if os_type.startswith("windows") else "vga",
            cpu=CpuConfig(vcpus=final_vcpus, max_vcpus=max(final_vcpus, final_vcpus * 2), sockets=1, cores=final_vcpus, threads=1, mode="host-passthrough"),
            memory=MemoryConfig(memory_mb=final_mem, max_memory_mb=max(final_mem, final_mem * 2), ballooning=True, hugepages=False),
            disks=disks,
            networks=[
                NetworkInterface(
                    mac=_gen_mac(),
                    type=network_type,  # type: ignore
                    source=network_source,
                    model=nic_model,  # type: ignore
                    link_state="up",
                    ip_address=ip_addr,
                )
            ],
            graphics=GraphicsInfo(type="vnc", listen="127.0.0.1", port=port, websocket_path=ws_path),
            cpu_usage_pct=8.0 if start_after_import else 0.0,
            memory_used_mb=int(final_mem * 0.4) if start_after_import else 0,
            uptime_seconds=3 if start_after_import else 0,
        )
        self.vms[final_name] = vm
        return vm

    def optimize_windows(self, name: str, req: WindowsOptimizeRequest) -> VmDetail:
        vm = self.get_vm(name)
        vm.hyperv_enabled = req.enable_hyperv
        vm.tpm_enabled = req.enable_tpm
        vm.video_model = req.video_model
        return vm

    def delete_vm(self, name: str, remove_storage: bool = False) -> dict:
        vm = self.get_vm(name)
        removed = []
        if remove_storage:
            for d in vm.disks:
                if d.device == "disk" and d.source:
                    removed.append(d.source)
                    for pool in self.pools.values():
                        pool.volumes = [v for v in pool.volumes if v.path != d.source]
        del self.vms[name]
        return {"deleted": name, "removed_files": removed}

    # ---------------- CPU / Memory ----------------
    def update_cpu(self, name: str, cfg: CpuConfig) -> VmDetail:
        vm = self.get_vm(name)
        cfg.max_vcpus = max(cfg.max_vcpus, cfg.vcpus)
        vm.cpu = cfg
        return vm

    def update_memory(self, name: str, cfg: MemoryConfig) -> VmDetail:
        vm = self.get_vm(name)
        cfg.max_memory_mb = max(cfg.max_memory_mb, cfg.memory_mb)
        vm.memory = cfg
        if vm.state == "running":
            vm.memory_used_mb = min(vm.memory_used_mb, cfg.memory_mb)
        return vm

    # ---------------- Storage ----------------
    def attach_disk(self, name: str, req: DiskAttachRequest) -> VmDetail:
        vm = self.get_vm(name)
        existing = [d.target for d in vm.disks]
        prefix = {"virtio": "vd", "scsi": "sd", "sata": "sd", "ide": "hd"}.get(req.bus, "vd")
        target = next(f"{prefix}{c}" for c in "abcdefghijklmnopqrstuvwxyz" if f"{prefix}{c}" not in existing)
        pool = self.pools.get(req.pool)
        pool_path = pool.path if pool else "/var/lib/libvirt/images"
        source = req.source_path
        if req.device == "disk" and not source:
            vname = req.volume_name or f"{name}-{target}.{req.format}"
            source = f"{pool_path}/{vname}"
            if pool:
                pool.volumes.append(
                    StorageVolume(
                        name=vname,
                        path=source,
                        format=req.format,
                        capacity_gb=req.size_gb,
                        allocation_gb=0.1,
                    )
                )
        vm.disks.append(
            DiskDevice(
                target=target,
                device=req.device,
                source=source,
                bus=req.bus,
                format="iso" if req.device == "cdrom" else req.format,
                cache=req.cache,
                size_gb=req.size_gb if req.device == "disk" else None,
                readonly=(req.device == "cdrom"),
            )
        )
        return vm

    def detach_disk(self, name: str, target: str) -> VmDetail:
        vm = self.get_vm(name)
        before = len(vm.disks)
        vm.disks = [d for d in vm.disks if d.target != target]
        if len(vm.disks) == before:
            raise KeyError(f"Disk '{target}' tidak ditemukan")
        return vm

    def resize_disk(self, name: str, target: str, req: DiskResizeRequest) -> VmDetail:
        vm = self.get_vm(name)
        for d in vm.disks:
            if d.target == target:
                if d.size_gb and req.new_size_gb < d.size_gb:
                    raise ValueError("Ukuran baru harus lebih besar dari ukuran saat ini")
                d.size_gb = req.new_size_gb
                for pool in self.pools.values():
                    for vol in pool.volumes:
                        if vol.path == d.source:
                            vol.capacity_gb = req.new_size_gb
                return vm
        raise KeyError(f"Disk '{target}' tidak ditemukan")

    def mount_iso(self, name: str, req: IsoMountRequest) -> VmDetail:
        vm = self.get_vm(name)
        for d in vm.disks:
            if d.device == "cdrom" and d.target == req.target:
                d.source = req.iso_path or None
                return vm
        vm.disks.append(
            DiskDevice(
                target=req.target,
                device="cdrom",
                source=req.iso_path or None,
                bus="sata",
                format="iso",
                cache="default",
                size_gb=None,
                readonly=True,
            )
        )
        return vm

    # ---------------- Networking ----------------
    def attach_nic(self, name: str, req: NicAttachRequest) -> VmDetail:
        vm = self.get_vm(name)
        vm.networks.append(
            NetworkInterface(
                mac=req.mac or _gen_mac(),
                type=req.type,
                source=req.source,
                model=req.model,
                link_state="up",
                ip_address=f"192.168.122.{random.randint(80, 240)}" if vm.state == "running" else None,
            )
        )
        return vm

    def update_nic(self, name: str, mac: str, req: NicUpdateRequest) -> VmDetail:
        vm = self.get_vm(name)
        for nic in vm.networks:
            if nic.mac.lower() == mac.lower():
                if req.source:
                    nic.source = req.source
                if req.model:
                    nic.model = req.model
                if req.link_state:
                    nic.link_state = req.link_state
                return vm
        raise KeyError(f"NIC '{mac}' tidak ditemukan")

    def detach_nic(self, name: str, mac: str) -> VmDetail:
        vm = self.get_vm(name)
        before = len(vm.networks)
        vm.networks = [n for n in vm.networks if n.mac.lower() != mac.lower()]
        if len(vm.networks) == before:
            raise KeyError(f"NIC '{mac}' tidak ditemukan")
        return vm

    # ---------------- Pools & Networks ----------------
    def list_storage_pools(self) -> List[StoragePoolInfo]:
        return list(self.pools.values())

    def create_volume(self, pool_name: str, req: VolumeCreateRequest) -> StoragePoolInfo:
        if pool_name not in self.pools:
            raise KeyError(f"Storage pool '{pool_name}' tidak ditemukan")
        pool = self.pools[pool_name]
        vname = req.name
        if not (vname.endswith(".qcow2") or vname.endswith(".raw") or vname.endswith(".img")):
            vname = f"{vname}.{req.format}"
        pool.volumes.append(
            StorageVolume(
                name=vname,
                path=f"{pool.path}/{vname}",
                format=req.format,
                capacity_gb=req.size_gb,
                allocation_gb=0.05,
            )
        )
        return pool

    def delete_volume(self, pool_name: str, vol_name: str) -> dict:
        if pool_name not in self.pools:
            raise KeyError(f"Storage pool '{pool_name}' tidak ditemukan")
        pool = self.pools[pool_name]
        pool.volumes = [v for v in pool.volumes if v.name != vol_name]
        return {"deleted": vol_name, "pool": pool_name}

    def create_storage_pool(self, req: StoragePoolCreateRequest) -> StoragePoolInfo:
        if req.name in self.pools:
            raise ValueError(f"Storage pool '{req.name}' sudah ada")
        pool = StoragePoolInfo(
            name=req.name,
            state="active",
            autostart=req.autostart,
            path=req.path,
            capacity_gb=250.0,
            allocation_gb=0.0,
            available_gb=250.0,
            volumes=[],
        )
        self.pools[req.name] = pool
        return pool

    def storage_pool_action(self, pool_name: str, action: str) -> StoragePoolInfo:
        if pool_name not in self.pools:
            raise KeyError(f"Storage pool '{pool_name}' tidak ditemukan")
        pool = self.pools[pool_name]
        if action == "start":
            pool.state = "active"
        elif action == "stop":
            pool.state = "inactive"
        elif action == "refresh":
            pass
        elif action == "autostart_on":
            pool.autostart = True
        elif action == "autostart_off":
            pool.autostart = False
        else:
            raise ValueError(f"Aksi storage pool tidak dikenal: {action}")
        return pool

    def delete_storage_pool(self, pool_name: str) -> dict:
        if pool_name not in self.pools:
            raise KeyError(f"Storage pool '{pool_name}' tidak ditemukan")
        del self.pools[pool_name]
        return {"deleted": pool_name}

    def list_networks(self) -> List[VirtualNetworkInfo]:
        return list(self.networks.values())

    def network_action(self, net_name: str, action: str) -> VirtualNetworkInfo:
        if net_name not in self.networks:
            raise KeyError(f"Network '{net_name}' tidak ditemukan")
        net = self.networks[net_name]
        if action == "start":
            net.active = True
        elif action == "stop":
            net.active = False
        elif action == "autostart_on":
            net.autostart = True
        elif action == "autostart_off":
            net.autostart = False
        else:
            raise ValueError(f"Aksi network tidak dikenal: {action}")
        return net

    def create_network(self, req: VirtualNetworkCreateRequest) -> VirtualNetworkInfo:
        if req.name in self.networks:
            raise ValueError(f"Network '{req.name}' sudah ada")
        net = VirtualNetworkInfo(
            name=req.name,
            uuid=str(uuid.uuid4()),
            active=True,
            autostart=req.autostart,
            bridge=req.bridge,
            forward_mode=req.forward_mode,
            subnet=f"{req.ip_address}/{req.netmask}",
            dhcp_start=req.dhcp_start if req.dhcp_enabled else None,
            dhcp_end=req.dhcp_end if req.dhcp_enabled else None,
        )
        self.networks[req.name] = net
        return net

    def delete_network(self, net_name: str) -> dict:
        if net_name not in self.networks:
            raise KeyError(f"Network '{net_name}' tidak ditemukan")
        del self.networks[net_name]
        return {"deleted": net_name}

    # ---------------- VM Snapshots ----------------
    def list_snapshots(self, name: str) -> List[SnapshotInfo]:
        self.get_vm(name)
        snaps = list(self.snapshots.get(name, []))
        snaps.sort(key=lambda s: s.created_at, reverse=True)
        return snaps

    def create_snapshot(self, name: str, req: SnapshotCreateRequest) -> SnapshotInfo:
        vm = self.get_vm(name)
        snaps = self.snapshots.setdefault(name, [])
        if any(s.name == req.name for s in snaps):
            raise ValueError(f"Snapshot '{req.name}' sudah ada pada VM '{name}'")
        for s in snaps:
            s.is_current = False
        new_snap = SnapshotInfo(
            name=req.name,
            description=req.description,
            state=vm.state,
            created_at=int(time.time()),
            is_current=True,
        )
        snaps.append(new_snap)
        return new_snap

    def revert_snapshot(self, name: str, snap_name: str) -> VmDetail:
        vm = self.get_vm(name)
        snaps = self.snapshots.get(name, [])
        target = next((s for s in snaps if s.name == snap_name), None)
        if target is None:
            raise KeyError(f"Snapshot '{snap_name}' tidak ditemukan")
        for s in snaps:
            s.is_current = (s.name == snap_name)
        if target.state in ("running", "paused", "shutoff"):
            vm.state = target.state  # type: ignore
        return vm

    def delete_snapshot(self, name: str, snap_name: str) -> dict:
        self.get_vm(name)
        snaps = self.snapshots.get(name, [])
        before = len(snaps)
        self.snapshots[name] = [s for s in snaps if s.name != snap_name]
        if len(self.snapshots[name]) == before:
            raise KeyError(f"Snapshot '{snap_name}' tidak ditemukan")
        return {"deleted": snap_name, "vm": name}

    # ---------------- Demo ISO Upload ----------------
    def register_demo_iso(self, pool_name: str, filename: str, size_bytes: int) -> str:
        if pool_name not in self.pools:
            raise KeyError(f"Storage pool '{pool_name}' tidak ditemukan")
        pool = self.pools[pool_name]
        path = f"{pool.path}/{filename}"
        size_gb = round(size_bytes / (1024 ** 3), 3)
        pool.volumes = [v for v in pool.volumes if v.name != filename]
        pool.volumes.append(
            StorageVolume(
                name=filename,
                path=path,
                format="iso",
                capacity_gb=max(0.01, size_gb),
                allocation_gb=max(0.01, size_gb),
            )
        )
        return path

