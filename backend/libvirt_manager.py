import os
import random
import re
import socket
import subprocess
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as xml_escape
from typing import List, Optional, Tuple

try:
    import libvirt  # type: ignore
except ImportError:
    libvirt = None

try:
    import psutil  # type: ignore
except ImportError:
    psutil = None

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


def _generate_mac() -> str:
    """Generate a valid KVM/QEMU locally-administered MAC address (52:54:00:xx:xx:xx)."""
    return "52:54:00:%02x:%02x:%02x" % (
        random.randint(0x00, 0xFF),
        random.randint(0x00, 0xFF),
        random.randint(0x00, 0xFF),
    )


def _next_target_dev(existing_targets: List[str], bus: str) -> str:
    prefix_map = {"virtio": "vd", "scsi": "sd", "sata": "sd", "ide": "hd"}
    prefix = prefix_map.get(bus, "vd")
    for ch in "abcdefghijklmnopqrstuvwxyz":
        cand = f"{prefix}{ch}"
        if cand not in existing_targets:
            return cand
    return f"{prefix}z"


def _map_state(state_int: int) -> str:
    if libvirt is None:
        return "unknown"
    mapping = {
        libvirt.VIR_DOMAIN_RUNNING: "running",
        libvirt.VIR_DOMAIN_BLOCKED: "running",
        libvirt.VIR_DOMAIN_PAUSED: "paused",
        libvirt.VIR_DOMAIN_SHUTDOWN: "shutoff",
        libvirt.VIR_DOMAIN_SHUTOFF: "shutoff",
        libvirt.VIR_DOMAIN_CRASHED: "crashed",
        libvirt.VIR_DOMAIN_PMSUSPENDED: "pmsuspended",
    }
    return mapping.get(state_int, "unknown")


class LibvirtManager:
    """Real KVM/QEMU hypervisor manager backed by libvirt."""

    def __init__(self, uri: str = "qemu:///system"):
        if libvirt is None:
            raise RuntimeError("libvirt-python is not installed")
        self.uri = uri
        self.conn = libvirt.open(uri)
        if self.conn is None:
            raise RuntimeError(f"Failed to connect to libvirt at {uri}")
        self.mode = "libvirt"

    def _ensure_conn(self):
        try:
            if self.conn is None or not self.conn.isAlive():
                self.conn = libvirt.open(self.uri)
        except Exception:
            self.conn = libvirt.open(self.uri)

    def _get_domain(self, name: str):
        self._ensure_conn()
        try:
            return self.conn.lookupByName(name)
        except Exception as exc:
            raise KeyError(f"VM '{name}' tidak ditemukan: {exc}")

    # ---------------- Host ----------------
    def get_host_info(self) -> HostInfo:
        self._ensure_conn()
        info = self.conn.getInfo()  # [arch, mem_mb, cpus, mhz, nodes, sockets, cores, threads]
        hostname = self.conn.getHostname() or socket.gethostname()
        hv_type = self.conn.getType()
        hv_ver = self.conn.getVersion()
        major = hv_ver // 1000000
        minor = (hv_ver % 1000000) // 1000
        rel = hv_ver % 1000
        hypervisor = f"{hv_type} {major}.{minor}.{rel}"

        cpu_model = info[0]
        try:
            with open("/proc/cpuinfo", "r", encoding="utf-8") as f:
                for line in f:
                    if line.lower().startswith("model name"):
                        cpu_model = line.split(":", 1)[1].strip()
                        break
        except OSError:
            pass

        cpu_usage = 0.0
        mem_total = int(info[1])
        mem_used = 0
        mem_free = mem_total
        uptime = 0

        if psutil is not None:
            cpu_usage = round(float(psutil.cpu_percent(interval=0.1)), 1)
            vm = psutil.virtual_memory()
            mem_total = int(vm.total // (1024 * 1024))
            mem_used = int(vm.used // (1024 * 1024))
            mem_free = int(vm.available // (1024 * 1024))
            import time
            uptime = int(time.time() - psutil.boot_time())

        domains = self.conn.listAllDomains()
        running = paused = shutoff = 0
        for dom in domains:
            st = _map_state(dom.state()[0])
            if st == "running":
                running += 1
            elif st == "paused":
                paused += 1
            else:
                shutoff += 1

        return HostInfo(
            mode="libvirt",
            libvirt_uri=self.uri,
            libvirt_error=None,
            hostname=hostname,
            hypervisor=hypervisor,
            cpu_model=cpu_model,
            cpu_cores=int(info[5] * info[6]) or int(info[2]),
            cpu_threads=int(info[2]),
            cpu_usage_pct=cpu_usage,
            memory_total_mb=mem_total,
            memory_used_mb=mem_used,
            memory_free_mb=mem_free,
            uptime_seconds=uptime,
            vms_total=len(domains),
            vms_running=running,
            vms_paused=paused,
            vms_shutoff=shutoff,
        )

    # ---------------- Parsing helpers ----------------
    def _parse_graphics(self, root: ET.Element, vm_name: str, is_active: bool) -> GraphicsInfo:
        g = root.find("./devices/graphics[@type='vnc']")
        if g is None:
            g = root.find("./devices/graphics")
        if g is None:
            return GraphicsInfo(type="none", listen="127.0.0.1", port=None, websocket_path=None)

        g_type = g.get("type", "vnc")
        listen = g.get("listen", "127.0.0.1")
        port_str = g.get("port")
        port: Optional[int] = None
        if port_str and port_str.isdigit() and int(port_str) > 0:
            port = int(port_str)
        ws_path = f"/ws/vnc/{vm_name}" if (is_active and port is not None) else None
        return GraphicsInfo(type=g_type, listen=listen, port=port, websocket_path=ws_path)

    def _parse_cpu(self, root: ET.Element) -> CpuConfig:
        vcpu_el = root.find("./vcpu")
        max_vcpus = int(vcpu_el.text) if (vcpu_el is not None and vcpu_el.text) else 1
        current_str = vcpu_el.get("current") if vcpu_el is not None else None
        vcpus = int(current_str) if (current_str and current_str.isdigit()) else max_vcpus

        cpu_el = root.find("./cpu")
        mode = "host-passthrough"
        sockets, cores, threads = 1, max_vcpus, 1
        if cpu_el is not None:
            m = cpu_el.get("mode", "custom")
            if m in ("host-passthrough", "host-model", "custom"):
                mode = m
            topo = cpu_el.find("./topology")
            if topo is not None:
                sockets = int(topo.get("sockets", "1"))
                cores = int(topo.get("cores", str(max_vcpus)))
                threads = int(topo.get("threads", "1"))
        return CpuConfig(
            vcpus=vcpus,
            max_vcpus=max_vcpus,
            sockets=sockets,
            cores=cores,
            threads=threads,
            mode=mode,  # type: ignore
        )

    def _parse_memory(self, root: ET.Element) -> MemoryConfig:
        def _to_mb(el: Optional[ET.Element], default_mb: int = 1024) -> int:
            if el is None or not el.text:
                return default_mb
            val = int(el.text)
            unit = (el.get("unit") or "KiB").lower()
            if unit in ("b", "bytes"):
                return max(128, val // (1024 * 1024))
            if unit in ("k", "kb", "kib"):
                return max(128, val // 1024)
            if unit in ("m", "mb", "mib"):
                return max(128, val)
            if unit in ("g", "gb", "gib"):
                return max(128, val * 1024)
            return max(128, val // 1024)

        max_mb = _to_mb(root.find("./memory"), 2048)
        cur_mb = _to_mb(root.find("./currentMemory"), max_mb)
        balloon_el = root.find("./devices/memballoon")
        ballooning = balloon_el is not None and balloon_el.get("model", "virtio") != "none"
        hugepages = root.find("./memoryBacking/hugepages") is not None
        return MemoryConfig(
            memory_mb=cur_mb,
            max_memory_mb=max_mb,
            ballooning=ballooning,
            hugepages=hugepages,
        )

    def _get_disk_size_gb(self, path: Optional[str]) -> Optional[float]:
        if not path or not os.path.exists(path):
            return None
        try:
            out = subprocess.check_output(
                ["qemu-img", "info", "--output=json", path],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=3,
            )
            import json
            data = json.loads(out)
            vsize = data.get("virtual-size")
            if vsize:
                return round(vsize / (1024 ** 3), 2)
        except Exception:
            try:
                return round(os.path.getsize(path) / (1024 ** 3), 2)
            except OSError:
                return None
        return None

    def _parse_disks(self, root: ET.Element) -> List[DiskDevice]:
        disks: List[DiskDevice] = []
        for d in root.findall("./devices/disk"):
            dev_type = d.get("device", "disk")
            if dev_type not in ("disk", "cdrom"):
                continue
            target_el = d.find("./target")
            source_el = d.find("./source")
            driver_el = d.find("./driver")
            target = target_el.get("dev", "vda") if target_el is not None else "vda"
            bus = target_el.get("bus", "virtio") if target_el is not None else "virtio"
            if bus not in ("virtio", "scsi", "sata", "ide"):
                bus = "virtio"
            source = None
            if source_el is not None:
                source = source_el.get("file") or source_el.get("dev")
            fmt = driver_el.get("type", "qcow2") if driver_el is not None else "raw"
            if dev_type == "cdrom":
                fmt = "iso"
            elif fmt not in ("qcow2", "raw"):
                fmt = "raw"
            cache = driver_el.get("cache", "default") if driver_el is not None else "default"
            if cache not in ("none", "writeback", "writethrough", "default"):
                cache = "default"
            readonly = d.find("./readonly") is not None or dev_type == "cdrom"
            disks.append(
                DiskDevice(
                    target=target,
                    device=dev_type,  # type: ignore
                    source=source,
                    bus=bus,  # type: ignore
                    format=fmt,  # type: ignore
                    cache=cache,  # type: ignore
                    size_gb=self._get_disk_size_gb(source),
                    readonly=readonly,
                )
            )
        return disks

    def _get_domain_ips(self, dom) -> dict:
        ip_by_mac = {}
        if not dom.isActive():
            return ip_by_mac
        for source in (
            libvirt.VIR_DOMAIN_INTERFACE_ADDRESSES_SRC_LEASE,
            libvirt.VIR_DOMAIN_INTERFACE_ADDRESSES_SRC_AGENT,
        ):
            try:
                ifaces = dom.interfaceAddresses(source, 0)
                for _name, val in ifaces.items():
                    hw = (val.get("hwaddr") or "").lower()
                    addrs = val.get("addrs") or []
                    for a in addrs:
                        if a.get("type") == 0 and a.get("addr"):  # IPv4
                            ip_by_mac[hw] = a["addr"]
                            break
            except Exception:
                continue
        return ip_by_mac

    def _parse_networks(self, root: ET.Element, ip_by_mac: dict) -> List[NetworkInterface]:
        nics: List[NetworkInterface] = []
        for iface in root.findall("./devices/interface"):
            itype = iface.get("type", "network")
            if itype not in ("network", "bridge", "direct"):
                itype = "network"
            mac_el = iface.find("./mac")
            src_el = iface.find("./source")
            model_el = iface.find("./model")
            link_el = iface.find("./link")

            mac = mac_el.get("address", "") if mac_el is not None else ""
            source = ""
            if src_el is not None:
                source = src_el.get("network") or src_el.get("bridge") or src_el.get("dev") or ""
            model = model_el.get("type", "virtio") if model_el is not None else "virtio"
            if model not in ("virtio", "e1000e", "e1000", "e1000-82545em", "vmxnet3", "rtl8139"):
                model = "virtio"
            link_state = link_el.get("state", "up") if link_el is not None else "up"
            if link_state not in ("up", "down"):
                link_state = "up"

            nics.append(
                NetworkInterface(
                    mac=mac,
                    type=itype,  # type: ignore
                    source=source,
                    model=model,  # type: ignore
                    link_state=link_state,  # type: ignore
                    ip_address=ip_by_mac.get(mac.lower()),
                )
            )
        return nics

    # ---------------- VM Operations ----------------
    def list_vms(self) -> List[VmSummary]:
        self._ensure_conn()
        result: List[VmSummary] = []
        for dom in self.conn.listAllDomains():
            st = _map_state(dom.state()[0])
            is_active = bool(dom.isActive())
            xml_str = dom.XMLDesc(0)
            root = ET.fromstring(xml_str)
            cpu = self._parse_cpu(root)
            mem = self._parse_memory(root)
            graphics = self._parse_graphics(root, dom.name(), is_active)
            ip_map = self._get_domain_ips(dom)
            first_ip = next(iter(ip_map.values()), None)
            title_el = root.find("./title")
            os_hint = title_el.text.strip() if (title_el is not None and title_el.text) else "Linux / KVM"

            mem_used = 0
            if is_active:
                try:
                    stats = dom.memoryStats()
                    rss = stats.get("rss") or stats.get("actual") or 0
                    mem_used = int(rss // 1024)
                except Exception:
                    mem_used = mem.memory_mb

            result.append(
                VmSummary(
                    name=dom.name(),
                    uuid=dom.UUIDString(),
                    state=st,  # type: ignore
                    vcpus=cpu.vcpus,
                    memory_mb=mem.memory_mb,
                    cpu_usage_pct=0.0,
                    memory_used_mb=mem_used,
                    vnc_port=graphics.port,
                    ip_address=first_ip,
                    autostart=bool(dom.autostart()),
                    os_hint=os_hint,
                )
            )
        result.sort(key=lambda x: x.name.lower())
        return result

    def get_vm(self, name: str) -> VmDetail:
        dom = self._get_domain(name)
        st = _map_state(dom.state()[0])
        is_active = bool(dom.isActive())
        xml_str = dom.XMLDesc(0)
        root = ET.fromstring(xml_str)

        cpu = self._parse_cpu(root)
        mem = self._parse_memory(root)
        disks = self._parse_disks(root)
        ip_map = self._get_domain_ips(dom)
        nics = self._parse_networks(root, ip_map)
        graphics = self._parse_graphics(root, dom.name(), is_active)
        title_el = root.find("./title")
        os_hint = title_el.text.strip() if (title_el is not None and title_el.text) else "Linux / KVM"

        domain_type = "qemu" if root.get("type") == "qemu" else "kvm"
        os_el = root.find("./os")
        is_uefi = False
        arch = "x86_64"
        if os_el is not None:
            if os_el.get("firmware") == "efi" or os_el.find("./loader") is not None:
                is_uefi = True
            os_type_el = os_el.find("./type")
            if os_type_el is not None and os_type_el.get("arch") == "aarch64":
                arch = "aarch64"
        hyperv_enabled = root.find("./features/hyperv") is not None
        tpm_enabled = root.find("./devices/tpm") is not None
        vid_el = root.find("./devices/video/model")
        video_model = vid_el.get("type", "virtio") if vid_el is not None else "virtio"

        mem_used = 0
        if is_active:
            try:
                stats = dom.memoryStats()
                rss = stats.get("rss") or stats.get("actual") or 0
                mem_used = int(rss // 1024)
            except Exception:
                mem_used = mem.memory_mb

        return VmDetail(
            name=dom.name(),
            uuid=dom.UUIDString(),
            state=st,  # type: ignore
            autostart=bool(dom.autostart()),
            os_hint=os_hint,
            domain_type=domain_type,  # type: ignore
            arch=arch,  # type: ignore
            firmware="uefi" if is_uefi else "bios",
            hyperv_enabled=hyperv_enabled,
            tpm_enabled=tpm_enabled,
            video_model=video_model,
            cpu=cpu,
            memory=mem,
            disks=disks,
            networks=nics,
            graphics=graphics,
            cpu_usage_pct=0.0,
            memory_used_mb=mem_used,
            uptime_seconds=0,
        )

    def get_vnc_target(self, name: str) -> Tuple[str, int]:
        dom = self._get_domain(name)
        if not dom.isActive():
            raise RuntimeError(f"VM '{name}' tidak sedang berjalan (status bukan running)")
        root = ET.fromstring(dom.XMLDesc(0))
        g = self._parse_graphics(root, name, True)
        if g.port is None:
            raise RuntimeError(f"VM '{name}' tidak memiliki port VNC aktif")
        host = g.listen if g.listen not in ("0.0.0.0", "::", "") else "127.0.0.1"
        return host, g.port

    def get_vm_xml(self, name: str) -> str:
        dom = self._get_domain(name)
        return dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE)

    def update_vm_xml(self, name: str, xml_content: str) -> VmDetail:
        self._ensure_conn()
        self.conn.defineXML(xml_content)
        return self.get_vm(name)

    def vm_action(self, name: str, action: str) -> VmDetail:
        dom = self._get_domain(name)
        if action == "start":
            if not dom.isActive():
                dom.create()
        elif action == "shutdown":
            if dom.isActive():
                dom.shutdown()
        elif action == "force_off":
            if dom.isActive():
                dom.destroy()
        elif action == "reboot":
            if dom.isActive():
                dom.reboot(0)
        elif action == "pause":
            if dom.isActive():
                dom.suspend()
        elif action == "resume":
            dom.resume()
        elif action == "autostart_on":
            dom.setAutostart(1)
        elif action == "autostart_off":
            dom.setAutostart(0)
        else:
            raise ValueError(f"Aksi tidak dikenal: {action}")
        return self.get_vm(name)

    def create_vm(self, req: VmCreateRequest) -> VmDetail:
        self._ensure_conn()
        # 1. Create disk volume in storage pool
        if req.storage_pool == "default":
            self._ensure_default_pool()
        pool = self.conn.storagePoolLookupByName(req.storage_pool)
        if not pool.isActive():
            pool.create(0)
        pool_root = ET.fromstring(pool.XMLDesc(0))
        pool_path_el = pool_root.find("./target/path")
        pool_path = pool_path_el.text if (pool_path_el is not None and pool_path_el.text) else "/var/lib/libvirt/images"

        ext = "qcow2" if req.disk_format == "qcow2" else "img"
        safe_file_stem = re.sub(r"[^a-zA-Z0-9._-]+", "_", req.name.strip()).strip("_") or "vm"
        disk_path = os.path.join(pool_path, f"{safe_file_stem}.{ext}")
        if not os.path.exists(disk_path):
            subprocess.check_call(
                ["qemu-img", "create", "-f", req.disk_format, disk_path, f"{req.disk_size_gb}G"],
                stderr=subprocess.STDOUT,
            )
            try:
                pool.refresh(0)
            except Exception:
                pass

        # 2. Build domain XML (KVM or pure QEMU TCG, x86_64 or ARM64/aarch64, Linux / Windows / OS X)
        mac = _generate_mac()
        mem_kib = req.memory_mb * 1024

        is_win = req.os_type in ("windows11", "windows10")
        is_osx_x86 = req.os_type == "osx_x86"
        is_osx_arm = req.os_type == "osx_arm"
        is_osx = is_osx_x86 or is_osx_arm

        # Force pure QEMU TCG (no KVM) for OS X x86 / ARM or when domain_type='qemu' / cross-arch aarch64
        arch = "aarch64" if (is_osx_arm or req.arch == "aarch64") else "x86_64"
        domain_type = "qemu" if (is_osx or req.domain_type == "qemu" or arch == "aarch64") else "kvm"
        is_arm = arch == "aarch64"

        use_hyperv = (req.enable_hyperv or is_win) and (not is_osx) and (not is_arm)
        use_uefi = req.firmware == "uefi" or req.os_type == "windows11" or is_osx or is_arm
        use_secboot = (req.secure_boot or req.os_type == "windows11") and (not is_osx) and (not is_arm)
        use_tpm = (req.enable_tpm or req.os_type == "windows11") and (not is_osx)

        video_model = req.video_model
        if is_win and video_model == "virtio":
            video_model = "qxl"
        elif is_osx_x86 and video_model == "virtio":
            video_model = "vga"
        elif is_arm and video_model in ("qxl", "vga"):
            video_model = "ramfb"

        # Disk bus: ARM64 'virt' machine does not have SATA/IDE; use scsi or virtio
        disk_bus = req.disk_bus
        if is_arm and disk_bus == "sata":
            disk_bus = "scsi"
        elif is_osx_x86 and disk_bus == "virtio":
            disk_bus = "sata"

        cd_bus = "scsi" if is_arm else "sata"
        disk_target = _next_target_dev([], disk_bus)
        used_targets = [disk_target]

        extra_disks_xml = ""
        if req.opencore_image_path:
            oc_bus = "scsi" if is_arm else "sata"
            oc_target = _next_target_dev(used_targets, oc_bus)
            used_targets.append(oc_target)
            oc_fmt = "qcow2" if req.opencore_image_path.lower().endswith(".qcow2") else "raw"
            extra_disks_xml += f"""
            <disk type='file' device='disk'>
              <driver name='qemu' type='{oc_fmt}' cache='writeback'/>
              <source file='{req.opencore_image_path}'/>
              <target dev='{oc_target}' bus='{oc_bus}'/>
            </disk>"""

        cd1_target = _next_target_dev(used_targets, cd_bus)
        used_targets.append(cd1_target)
        cd1_src = f"<source file='{req.iso_path}'/>" if req.iso_path else ""
        cdrom_xml = f"""
            <disk type='file' device='cdrom'>
              <driver name='qemu' type='raw'/>
              {cd1_src}
              <target dev='{cd1_target}' bus='{cd_bus}'/>
              <readonly/>
            </disk>"""

        if req.virtio_iso_path:
            cd2_target = _next_target_dev(used_targets, cd_bus)
            used_targets.append(cd2_target)
            cdrom_xml += f"""
            <disk type='file' device='cdrom'>
              <driver name='qemu' type='raw'/>
              <source file='{req.virtio_iso_path}'/>
              <target dev='{cd2_target}' bus='{cd_bus}'/>
              <readonly/>
            </disk>"""

        nic_model = req.nic_model
        if is_osx_x86 and nic_model == "virtio":
            nic_model = "e1000-82545em"
        elif is_arm and nic_model == "e1000-82545em":
            nic_model = "e1000e"

        if req.network_type == "bridge":
            nic_xml = f"""
            <interface type='bridge'>
              <mac address='{mac}'/>
              <source bridge='{req.network_source}'/>
              <model type='{nic_model}'/>
            </interface>"""
        else:
            nic_xml = f"""
            <interface type='network'>
              <mac address='{mac}'/>
              <source network='{req.network_source}'/>
              <model type='{nic_model}'/>
            </interface>"""

        # CPU configuration (host-passthrough is invalid for pure QEMU TCG!)
        if is_arm:
            cpu_xml = f"<cpu mode='custom' match='exact'><model fallback='allow'>max</model><topology sockets='1' cores='{req.vcpus}' threads='1'/></cpu>"
        elif is_osx_x86:
            cpu_xml = f"<cpu mode='custom' match='exact'><model fallback='allow'>Penryn</model><topology sockets='1' cores='{req.vcpus}' threads='1'/></cpu>"
        elif domain_type == "qemu" or req.cpu_mode == "custom":
            cpu_xml = f"<cpu mode='custom' match='exact'><model fallback='allow'>qemu64</model><topology sockets='1' cores='{req.vcpus}' threads='1'/></cpu>"
        else:
            cpu_xml = f"<cpu mode='{req.cpu_mode}'><topology sockets='1' cores='{req.vcpus}' threads='1'/></cpu>"

        machine_type = "virt" if is_arm else "q35"
        emulator_path = "/usr/bin/qemu-system-aarch64" if is_arm else "/usr/bin/qemu-system-x86_64"

        if use_uefi:
            fw_features = ""
            if use_secboot:
                fw_features = """
            <firmware>
              <feature enabled='yes' name='enrolled-keys'/>
              <feature enabled='yes' name='secure-boot'/>
            </firmware>"""
            elif is_osx_x86:
                fw_features = """
            <firmware>
              <feature enabled='no' name='secure-boot'/>
            </firmware>"""
            os_xml = f"""
          <os firmware='efi'>
            <type arch='{arch}' machine='{machine_type}'>hvm</type>{fw_features}
            <boot dev='hd'/>
            <boot dev='cdrom'/>
          </os>"""
        else:
            os_xml = f"""
          <os>
            <type arch='{arch}' machine='{machine_type}'>hvm</type>
            <boot dev='cdrom'/>
            <boot dev='hd'/>
          </os>"""

        if is_arm:
            features_xml = """
          <features>
            <acpi/>
            <gic version='3'/>
          </features>"""
            clock_xml = "<clock offset='utc'/>"
        elif use_hyperv:
            features_xml = """
          <features>
            <acpi/>
            <apic/>
            <hyperv mode='custom'>
              <relaxed state='on'/>
              <vapic state='on'/>
              <spinlocks state='on' retries='8191'/>
              <vpindex state='on'/>
              <runtime state='on'/>
              <synic state='on'/>
              <stimer state='on'>
                <direct state='on'/>
              </stimer>
              <frequencies state='on'/>
              <tlbflush state='on'/>
              <ipi state='on'/>
            </hyperv>
            <kvm>
              <hidden state='on'/>
            </kvm>
            <smm state='on'/>
          </features>"""
            clock_xml = """
          <clock offset='localtime'>
            <timer name='rtc' tickpolicy='catchup'/>
            <timer name='pit' tickpolicy='delay'/>
            <timer name='hpet' present='no'/>
            <timer name='hypervclock' present='yes'/>
          </clock>"""
        else:
            features_xml = """
          <features>
            <acpi/>
            <apic/>
          </features>"""
            clock_xml = "<clock offset='utc'/>"

        tpm_xml = ""
        if use_tpm:
            tpm_xml = """
            <tpm model='tpm-crb'>
              <backend type='emulator' version='2.0'/>
            </tpm>"""

        if video_model == "qxl":
            video_xml = "<video><model type='qxl' ram='65536' vram='65536' vgamem='32768' heads='1'/></video>"
        elif video_model == "vga":
            video_xml = "<video><model type='vga' vram='65536' heads='1'/></video>"
        elif video_model == "ramfb":
            video_xml = "<video><model type='ramfb'/></video>"
        else:
            video_xml = "<video><model type='virtio' heads='1'/></video>"

        scsi_ctrl_xml = "<controller type='scsi' model='virtio-scsi'/>" if (is_arm or disk_bus == "scsi") else ""
        usb_kbd_xml = "<input type='keyboard' bus='usb'/>" if (is_osx or is_arm) else ""
        disk_cache = "writeback" if (is_win or is_osx) else "none"

        # QEMU commandline extensions for OS X x86_64 (AppleSMC + SMBIOS + TCG CPU flags, no KVM)
        qemu_ns = " xmlns:qemu='http://libvirt.org/schemas/domain/qemu/1.0'" if is_osx else ""
        qemu_cmdline_xml = ""
        if is_osx_x86:
            osk_val = "ourhardworkbythesewordsguardedpleasedontsteal(c)AppleComputerInc"
            qemu_cmdline_xml = f"""
          <qemu:commandline>
            <qemu:arg value='-device'/>
            <qemu:arg value='isa-applesmc,osk={osk_val}'/>
            <qemu:arg value='-smbios'/>
            <qemu:arg value='type=2'/>
            <qemu:arg value='-global'/>
            <qemu:arg value='ICH9-LPC.acpi-pci-hotplug-with-bridge-support=off'/>
            <qemu:arg value='-cpu'/>
            <qemu:arg value='Penryn,kvm=off,vendor=GenuineIntel,+sse3,+sse4.2,+aes,+xsave,+avx,+xsaveopt,+xsavec,+xgetbv1,+avx2,+bmi2,+smep,+bmi1,+fma,+movbe'/>
          </qemu:commandline>"""
        elif is_osx_arm:
            qemu_cmdline_xml = """
          <qemu:commandline>
            <qemu:arg value='-accel'/>
            <qemu:arg value='tcg,thread=multi'/>
          </qemu:commandline>"""

        domain_xml = f"""
        <domain type='{domain_type}'{qemu_ns}>
          <name>{xml_escape(req.name)}</name>
          <title>{xml_escape(req.os_hint)}</title>
          <memory unit='KiB'>{mem_kib}</memory>
          <currentMemory unit='KiB'>{mem_kib}</currentMemory>
          <vcpu placement='static'>{req.vcpus}</vcpu>
          {cpu_xml}
          {os_xml}
          {features_xml}
          {clock_xml}
          <on_poweroff>destroy</on_poweroff>
          <on_reboot>restart</on_reboot>
          <on_crash>destroy</on_crash>
          <devices>
            <emulator>{emulator_path}</emulator>
            {scsi_ctrl_xml}
            <disk type='file' device='disk'>
              <driver name='qemu' type='{req.disk_format}' cache='{disk_cache}' discard='unmap' io='threads'/>
              <source file='{disk_path}'/>
              <target dev='{disk_target}' bus='{disk_bus}'/>
            </disk>
            {extra_disks_xml}
            {cdrom_xml}
            {nic_xml}
            <controller type='usb' model='qemu-xhci'/>
            <serial type='pty'>
              <target port='0'/>
            </serial>
            <console type='pty'>
              <target type='serial' port='0'/>
            </console>
            <channel type='unix'>
              <target type='virtio' name='org.qemu.guest_agent.0'/>
            </channel>
            {usb_kbd_xml}
            <input type='tablet' bus='usb'/>
            <graphics type='vnc' port='-1' autoport='yes' listen='127.0.0.1'/>
            {video_xml}
            {tpm_xml}
            <memballoon model='virtio'/>
          </devices>
          {qemu_cmdline_xml}
        </domain>
        """
        dom = self.conn.defineXML(domain_xml)
        dom.setAutostart(1 if req.autostart else 0)
        if req.start_after_create:
            dom.create()
        return self.get_vm(req.name)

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
        self._ensure_conn()
        if storage_pool == "default":
            self._ensure_default_pool()
        pool = self.conn.storagePoolLookupByName(storage_pool)
        if not pool.isActive():
            pool.create(0)
        pool_root = ET.fromstring(pool.XMLDesc(0))
        pool_path_el = pool_root.find("./target/path")
        pool_path = pool_path_el.text if (pool_path_el is not None and pool_path_el.text) else "/var/lib/libvirt/images"

        meta, converted_disks = extract_and_convert_ova(
            ova_path=ova_path,
            pool_path=pool_path,
            override_name=name,
            convert_disks=True,
        )
        try:
            pool.refresh(0)
        except Exception:
            pass

        final_name = meta.name
        final_vcpus = vcpus or meta.vcpus or 2
        final_mem_mb = memory_mb or meta.memory_mb or 2048
        is_win = os_type in ("windows10", "windows11") or ("windows" in meta.os_hint.lower())

        # Build XML with all converted disks attached
        used_targets: List[str] = []
        disks_xml = ""
        for dpath in converted_disks:
            tgt = _next_target_dev(used_targets, disk_bus)
            used_targets.append(tgt)
            disks_xml += f"""
            <disk type='file' device='disk'>
              <driver name='qemu' type='qcow2' cache='writeback' discard='unmap' io='threads'/>
              <source file='{xml_escape(dpath)}'/>
              <target dev='{tgt}' bus='{disk_bus}'/>
            </disk>"""

        cd_tgt = _next_target_dev(used_targets, "sata")
        disks_xml += f"""
            <disk type='file' device='cdrom'>
              <driver name='qemu' type='raw'/>
              <target dev='{cd_tgt}' bus='sata'/>
              <readonly/>
            </disk>"""

        mac = _generate_mac()
        if network_type == "bridge":
            nic_xml = f"""
            <interface type='bridge'>
              <mac address='{mac}'/>
              <source bridge='{xml_escape(network_source)}'/>
              <model type='{nic_model}'/>
            </interface>"""
        else:
            nic_xml = f"""
            <interface type='network'>
              <mac address='{mac}'/>
              <source network='{xml_escape(network_source)}'/>
              <model type='{nic_model}'/>
            </interface>"""

        use_uefi = firmware == "uefi" or os_type == "windows11"
        if use_uefi:
            os_xml = """
          <os firmware='efi'>
            <type arch='x86_64' machine='q35'>hvm</type>
            <boot dev='hd'/>
            <boot dev='cdrom'/>
          </os>"""
        else:
            os_xml = """
          <os>
            <type arch='x86_64' machine='q35'>hvm</type>
            <boot dev='hd'/>
            <boot dev='cdrom'/>
          </os>"""

        if is_win:
            features_xml = """
          <features>
            <acpi/>
            <apic/>
            <hyperv mode='custom'>
              <relaxed state='on'/>
              <vapic state='on'/>
              <spinlocks state='on' retries='8191'/>
              <vpindex state='on'/>
              <runtime state='on'/>
              <synic state='on'/>
              <stimer state='on'><direct state='on'/></stimer>
            </hyperv>
          </features>"""
            clock_xml = """
          <clock offset='localtime'>
            <timer name='rtc' tickpolicy='catchup'/>
            <timer name='pit' tickpolicy='delay'/>
            <timer name='hpet' present='no'/>
            <timer name='hypervclock' present='yes'/>
          </clock>"""
            video_xml = "<video><model type='qxl' ram='65536' vram='65536' vgamem='32768' heads='1'/></video>"
        else:
            features_xml = "<features><acpi/><apic/></features>"
            clock_xml = "<clock offset='utc'/>"
            video_xml = "<video><model type='vga' vram='32768' heads='1'/></video>"

        tpm_xml = (
            "<tpm model='tpm-crb'><backend type='emulator' version='2.0'/></tpm>"
            if os_type == "windows11"
            else ""
        )

        domain_xml = f"""
        <domain type='kvm'>
          <name>{xml_escape(final_name)}</name>
          <title>{xml_escape(meta.os_hint)} (Imported OVA)</title>
          <memory unit='KiB'>{final_mem_mb * 1024}</memory>
          <currentMemory unit='KiB'>{final_mem_mb * 1024}</currentMemory>
          <vcpu placement='static'>{final_vcpus}</vcpu>
          <cpu mode='host-passthrough'><topology sockets='1' cores='{final_vcpus}' threads='1'/></cpu>
          {os_xml}
          {features_xml}
          {clock_xml}
          <on_poweroff>destroy</on_poweroff>
          <on_reboot>restart</on_reboot>
          <on_crash>destroy</on_crash>
          <devices>
            {disks_xml}
            {nic_xml}
            <controller type='usb' model='qemu-xhci'/>
            <serial type='pty'><target port='0'/></serial>
            <console type='pty'><target type='serial' port='0'/></console>
            <channel type='unix'><target type='virtio' name='org.qemu.guest_agent.0'/></channel>
            <input type='tablet' bus='usb'/>
            <graphics type='vnc' port='-1' autoport='yes' listen='127.0.0.1'/>
            {video_xml}
            {tpm_xml}
            <memballoon model='virtio'/>
          </devices>
        </domain>
        """
        dom = self.conn.defineXML(domain_xml)
        if start_after_import:
            dom.create()
        return self.get_vm(final_name)

    def optimize_windows(self, name: str, req: WindowsOptimizeRequest) -> VmDetail:
        """Apply Windows KVM best-practice enlightenments, clock, video, USB tablet, and optional TPM 2.0 to an existing VM."""
        dom = self._get_domain(name)
        xml_str = dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE)
        root = ET.fromstring(xml_str)

        # 1. Features: Hyper-V enlightenments + KVM hidden
        features = root.find("./features")
        if features is None:
            features = ET.SubElement(root, "features")
        if features.find("./acpi") is None:
            ET.SubElement(features, "acpi")
        if features.find("./apic") is None:
            ET.SubElement(features, "apic")

        old_hv = features.find("./hyperv")
        if old_hv is not None:
            features.remove(old_hv)
        if req.enable_hyperv:
            hv = ET.SubElement(features, "hyperv", {"mode": "custom"})
            for tag in ("relaxed", "vapic", "vpindex", "runtime", "synic", "frequencies", "tlbflush", "ipi"):
                ET.SubElement(hv, tag, {"state": "on"})
            ET.SubElement(hv, "spinlocks", {"state": "on", "retries": "8191"})
            st = ET.SubElement(hv, "stimer", {"state": "on"})
            ET.SubElement(st, "direct", {"state": "on"})
            if features.find("./kvm") is None:
                kvm_el = ET.SubElement(features, "kvm")
                ET.SubElement(kvm_el, "hidden", {"state": "on"})

        # 2. Clock: localtime + hypervclock
        old_clock = root.find("./clock")
        if old_clock is not None:
            root.remove(old_clock)
        clock = ET.SubElement(root, "clock", {"offset": "localtime" if req.clock_localtime else "utc"})
        ET.SubElement(clock, "timer", {"name": "rtc", "tickpolicy": "catchup"})
        ET.SubElement(clock, "timer", {"name": "pit", "tickpolicy": "delay"})
        ET.SubElement(clock, "timer", {"name": "hpet", "present": "no"})
        if req.enable_hyperv:
            ET.SubElement(clock, "timer", {"name": "hypervclock", "present": "yes"})

        devices = root.find("./devices")
        if devices is not None:
            # 3. Video model (QXL / VGA / VirtIO)
            vid = devices.find("./video")
            if vid is None:
                vid = ET.SubElement(devices, "video")
            for child in list(vid):
                vid.remove(child)
            if req.video_model == "qxl":
                ET.SubElement(vid, "model", {"type": "qxl", "ram": "65536", "vram": "65536", "vgamem": "32768", "heads": "1"})
            elif req.video_model == "vga":
                ET.SubElement(vid, "model", {"type": "vga", "vram": "32768", "heads": "1"})
            else:
                ET.SubElement(vid, "model", {"type": "virtio", "heads": "1"})

            # 4. USB tablet for accurate noVNC mouse
            if devices.find("./input[@type='tablet']") is None:
                ET.SubElement(devices, "input", {"type": "tablet", "bus": "usb"})

            # 5. QEMU Guest Agent channel
            has_ga = any(
                (c.find("./target") is not None and c.find("./target").get("name") == "org.qemu.guest_agent.0")
                for c in devices.findall("./channel")
            )
            if not has_ga:
                ch = ET.SubElement(devices, "channel", {"type": "unix"})
                ET.SubElement(ch, "target", {"type": "virtio", "name": "org.qemu.guest_agent.0"})

            # 6. TPM 2.0 (swtpm)
            old_tpm = devices.find("./tpm")
            if req.enable_tpm and old_tpm is None:
                tpm = ET.SubElement(devices, "tpm", {"model": "tpm-crb"})
                ET.SubElement(tpm, "backend", {"type": "emulator", "version": "2.0"})
            elif not req.enable_tpm and old_tpm is not None:
                devices.remove(old_tpm)

        self.conn.defineXML(ET.tostring(root, encoding="unicode"))
        return self.get_vm(name)

    def delete_vm(self, name: str, remove_storage: bool = False) -> dict:
        dom = self._get_domain(name)
        xml_str = dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE)
        root = ET.fromstring(xml_str)
        disks = self._parse_disks(root)

        if dom.isActive():
            dom.destroy()
        dom.undefine()

        removed_files = []
        if remove_storage:
            for d in disks:
                if d.device == "disk" and d.source and os.path.exists(d.source):
                    try:
                        os.remove(d.source)
                        removed_files.append(d.source)
                    except OSError:
                        pass
        return {"deleted": name, "removed_files": removed_files}

    # ---------------- CPU & Memory Settings ----------------
    def update_cpu(self, name: str, cfg: CpuConfig) -> VmDetail:
        dom = self._get_domain(name)
        xml_str = dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE)
        root = ET.fromstring(xml_str)

        max_v = max(cfg.max_vcpus, cfg.vcpus)
        vcpu_el = root.find("./vcpu")
        if vcpu_el is None:
            vcpu_el = ET.SubElement(root, "vcpu")
        vcpu_el.text = str(max_v)
        vcpu_el.set("current", str(cfg.vcpus))

        cpu_el = root.find("./cpu")
        if cpu_el is None:
            cpu_el = ET.SubElement(root, "cpu")
        cpu_el.set("mode", cfg.mode)
        if cfg.mode != "custom":
            for child in list(cpu_el):
                if child.tag == "model":
                    cpu_el.remove(child)
        topo = cpu_el.find("./topology")
        if topo is None:
            topo = ET.SubElement(cpu_el, "topology")
        topo.set("sockets", str(cfg.sockets))
        topo.set("cores", str(cfg.cores))
        topo.set("threads", str(cfg.threads))

        self.conn.defineXML(ET.tostring(root, encoding="unicode"))
        if dom.isActive():
            try:
                dom.setVcpusFlags(cfg.vcpus, libvirt.VIR_DOMAIN_AFFECT_LIVE)
            except Exception:
                pass
        return self.get_vm(name)

    def update_memory(self, name: str, cfg: MemoryConfig) -> VmDetail:
        dom = self._get_domain(name)
        xml_str = dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE)
        root = ET.fromstring(xml_str)

        max_mb = max(cfg.max_memory_mb, cfg.memory_mb)
        mem_el = root.find("./memory")
        if mem_el is None:
            mem_el = ET.SubElement(root, "memory")
        mem_el.set("unit", "KiB")
        mem_el.text = str(max_mb * 1024)

        cur_el = root.find("./currentMemory")
        if cur_el is None:
            cur_el = ET.SubElement(root, "currentMemory")
        cur_el.set("unit", "KiB")
        cur_el.text = str(cfg.memory_mb * 1024)

        devices = root.find("./devices")
        if devices is not None:
            balloon = devices.find("./memballoon")
            if balloon is None:
                balloon = ET.SubElement(devices, "memballoon")
            balloon.set("model", "virtio" if cfg.ballooning else "none")

        mb_el = root.find("./memoryBacking")
        if cfg.hugepages:
            if mb_el is None:
                mb_el = ET.SubElement(root, "memoryBacking")
            if mb_el.find("./hugepages") is None:
                ET.SubElement(mb_el, "hugepages")
        elif mb_el is not None:
            hp = mb_el.find("./hugepages")
            if hp is not None:
                mb_el.remove(hp)

        self.conn.defineXML(ET.tostring(root, encoding="unicode"))
        if dom.isActive():
            try:
                dom.setMemoryFlags(cfg.memory_mb * 1024, libvirt.VIR_DOMAIN_AFFECT_LIVE)
            except Exception:
                pass
        return self.get_vm(name)

    # ---------------- VM Storage ----------------
    def attach_disk(self, name: str, req: DiskAttachRequest) -> VmDetail:
        dom = self._get_domain(name)
        xml_str = dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE)
        root = ET.fromstring(xml_str)
        existing = [d.target for d in self._parse_disks(root)]
        target = _next_target_dev(existing, req.bus)

        source_path = req.source_path
        if req.device == "disk" and not source_path:
            if req.pool == "default":
                self._ensure_default_pool()
            pool = self.conn.storagePoolLookupByName(req.pool)
            if not pool.isActive():
                pool.create(0)
            pool_root = ET.fromstring(pool.XMLDesc(0))
            pool_path_el = pool_root.find("./target/path")
            pool_path = pool_path_el.text if (pool_path_el is not None and pool_path_el.text) else "/var/lib/libvirt/images"
            safe_stem = re.sub(r"[^a-zA-Z0-9._-]+", "_", name.strip()).strip("_") or "vm"
            vol_name = req.volume_name or f"{safe_stem}-{target}.{req.format}"
            source_path = os.path.join(pool_path, vol_name)
            if not os.path.exists(source_path):
                subprocess.check_call(
                    ["qemu-img", "create", "-f", req.format, source_path, f"{req.size_gb}G"]
                )
                try:
                    pool.refresh(0)
                except Exception:
                    pass

        devices = root.find("./devices")
        disk_el = ET.SubElement(devices, "disk", {"type": "file", "device": req.device})  # type: ignore
        drv_type = "raw" if req.device == "cdrom" else req.format
        ET.SubElement(disk_el, "driver", {"name": "qemu", "type": drv_type, "cache": req.cache})
        if source_path:
            ET.SubElement(disk_el, "source", {"file": source_path})
        ET.SubElement(disk_el, "target", {"dev": target, "bus": req.bus})
        if req.device == "cdrom":
            ET.SubElement(disk_el, "readonly")

        self.conn.defineXML(ET.tostring(root, encoding="unicode"))
        if dom.isActive() and req.device == "disk":
            try:
                dom.attachDeviceFlags(
                    ET.tostring(disk_el, encoding="unicode"),
                    libvirt.VIR_DOMAIN_AFFECT_LIVE,
                )
            except Exception:
                pass
        return self.get_vm(name)

    def detach_disk(self, name: str, target: str) -> VmDetail:
        dom = self._get_domain(name)
        xml_str = dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE)
        root = ET.fromstring(xml_str)
        devices = root.find("./devices")
        removed_xml = None
        if devices is not None:
            for d in list(devices.findall("./disk")):
                t = d.find("./target")
                if t is not None and t.get("dev") == target:
                    removed_xml = ET.tostring(d, encoding="unicode")
                    devices.remove(d)
                    break
        if removed_xml is None:
            raise KeyError(f"Disk '{target}' tidak ditemukan pada VM '{name}'")
        self.conn.defineXML(ET.tostring(root, encoding="unicode"))
        if dom.isActive():
            try:
                dom.detachDeviceFlags(removed_xml, libvirt.VIR_DOMAIN_AFFECT_LIVE)
            except Exception:
                pass
        return self.get_vm(name)

    def resize_disk(self, name: str, target: str, req: DiskResizeRequest) -> VmDetail:
        dom = self._get_domain(name)
        xml_str = dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE)
        root = ET.fromstring(xml_str)
        disks = self._parse_disks(root)
        disk = next((d for d in disks if d.target == target), None)
        if disk is None or not disk.source:
            raise KeyError(f"Disk '{target}' tidak ditemukan atau tidak memiliki file sumber")

        if dom.isActive():
            size_kb = int(req.new_size_gb * 1024 * 1024)
            dom.blockResize(target, size_kb, 0)
        else:
            subprocess.check_call(["qemu-img", "resize", disk.source, f"{req.new_size_gb}G"])
        return self.get_vm(name)

    def mount_iso(self, name: str, req: IsoMountRequest) -> VmDetail:
        dom = self._get_domain(name)
        xml_str = dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE)
        root = ET.fromstring(xml_str)
        devices = root.find("./devices")
        cd_el = None
        if devices is not None:
            for d in devices.findall("./disk[@device='cdrom']"):
                t = d.find("./target")
                if t is not None and t.get("dev") == req.target:
                    cd_el = d
                    break
            if cd_el is None:
                cd_el = ET.SubElement(devices, "disk", {"type": "file", "device": "cdrom"})
                ET.SubElement(cd_el, "driver", {"name": "qemu", "type": "raw"})
                ET.SubElement(cd_el, "target", {"dev": req.target, "bus": "sata"})
                ET.SubElement(cd_el, "readonly")

        src = cd_el.find("./source")
        if req.iso_path:
            if src is None:
                src = ET.SubElement(cd_el, "source")
            src.set("file", req.iso_path)
        elif src is not None:
            cd_el.remove(src)

        self.conn.defineXML(ET.tostring(root, encoding="unicode"))
        if dom.isActive():
            try:
                dom.updateDeviceFlags(
                    ET.tostring(cd_el, encoding="unicode"),
                    libvirt.VIR_DOMAIN_AFFECT_LIVE,
                )
            except Exception:
                pass
        return self.get_vm(name)

    # ---------------- VM Networking ----------------
    def attach_nic(self, name: str, req: NicAttachRequest) -> VmDetail:
        dom = self._get_domain(name)
        xml_str = dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE)
        root = ET.fromstring(xml_str)
        devices = root.find("./devices")
        mac = req.mac or _generate_mac()

        iface = ET.SubElement(devices, "interface", {"type": req.type})  # type: ignore
        ET.SubElement(iface, "mac", {"address": mac})
        if req.type == "bridge":
            ET.SubElement(iface, "source", {"bridge": req.source})
        else:
            ET.SubElement(iface, "source", {"network": req.source})
        ET.SubElement(iface, "model", {"type": req.model})
        ET.SubElement(iface, "link", {"state": "up"})

        self.conn.defineXML(ET.tostring(root, encoding="unicode"))
        if dom.isActive():
            try:
                dom.attachDeviceFlags(
                    ET.tostring(iface, encoding="unicode"),
                    libvirt.VIR_DOMAIN_AFFECT_LIVE,
                )
            except Exception:
                pass
        return self.get_vm(name)

    def update_nic(self, name: str, mac: str, req: NicUpdateRequest) -> VmDetail:
        dom = self._get_domain(name)
        xml_str = dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE)
        root = ET.fromstring(xml_str)
        target_iface = None
        for iface in root.findall("./devices/interface"):
            m = iface.find("./mac")
            if m is not None and (m.get("address", "").lower() == mac.lower()):
                target_iface = iface
                break
        if target_iface is None:
            raise KeyError(f"NIC dengan MAC '{mac}' tidak ditemukan")

        if req.source:
            src = target_iface.find("./source")
            if src is not None:
                if "network" in src.attrib:
                    src.set("network", req.source)
                elif "bridge" in src.attrib:
                    src.set("bridge", req.source)
        if req.model:
            mdl = target_iface.find("./model")
            if mdl is None:
                mdl = ET.SubElement(target_iface, "model")
            mdl.set("type", req.model)
        if req.link_state:
            lnk = target_iface.find("./link")
            if lnk is None:
                lnk = ET.SubElement(target_iface, "link")
            lnk.set("state", req.link_state)

        self.conn.defineXML(ET.tostring(root, encoding="unicode"))
        if dom.isActive():
            try:
                dom.updateDeviceFlags(
                    ET.tostring(target_iface, encoding="unicode"),
                    libvirt.VIR_DOMAIN_AFFECT_LIVE,
                )
            except Exception:
                pass
        return self.get_vm(name)

    def detach_nic(self, name: str, mac: str) -> VmDetail:
        dom = self._get_domain(name)
        xml_str = dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE)
        root = ET.fromstring(xml_str)
        devices = root.find("./devices")
        removed_xml = None
        if devices is not None:
            for iface in list(devices.findall("./interface")):
                m = iface.find("./mac")
                if m is not None and (m.get("address", "").lower() == mac.lower()):
                    removed_xml = ET.tostring(iface, encoding="unicode")
                    devices.remove(iface)
                    break
        if removed_xml is None:
            raise KeyError(f"NIC dengan MAC '{mac}' tidak ditemukan")
        self.conn.defineXML(ET.tostring(root, encoding="unicode"))
        if dom.isActive():
            try:
                dom.detachDeviceFlags(removed_xml, libvirt.VIR_DOMAIN_AFFECT_LIVE)
            except Exception:
                pass
        return self.get_vm(name)

    # ---------------- Host Storage Pools ----------------
    def _ensure_default_pool(self) -> None:
        self._ensure_conn()
        try:
            p = self.conn.storagePoolLookupByName("default")
            if not p.isActive():
                p.create(0)
            return
        except Exception:
            pass
        # Auto-create standard libvirt 'default' pool at /var/lib/libvirt/images
        try:
            self.create_storage_pool(
                StoragePoolCreateRequest(
                    name="default",
                    path="/var/lib/libvirt/images",
                    autostart=True,
                )
            )
        except Exception:
            pass

    def list_storage_pools(self) -> List[StoragePoolInfo]:
        self._ensure_conn()
        raw_pools = self.conn.listAllStoragePools()
        if not raw_pools:
            self._ensure_default_pool()
            raw_pools = self.conn.listAllStoragePools()
        pools: List[StoragePoolInfo] = []
        for p in raw_pools:
            active = bool(p.isActive())
            info = p.info()  # [state, capacity, allocation, available]
            root = ET.fromstring(p.XMLDesc(0))
            path_el = root.find("./target/path")
            path = path_el.text if (path_el is not None and path_el.text) else ""
            vols: List[StorageVolume] = []
            if active:
                try:
                    p.refresh(0)
                except Exception:
                    pass
                for v in p.listAllVolumes():
                    vinfo = v.info()  # [type, capacity, allocation]
                    vroot = ET.fromstring(v.XMLDesc(0))
                    fmt_el = vroot.find("./target/format")
                    fmt = fmt_el.get("type", "raw") if fmt_el is not None else "raw"
                    vols.append(
                        StorageVolume(
                            name=v.name(),
                            path=v.path(),
                            format=fmt,
                            capacity_gb=round(vinfo[1] / (1024 ** 3), 2),
                            allocation_gb=round(vinfo[2] / (1024 ** 3), 2),
                        )
                    )
            pools.append(
                StoragePoolInfo(
                    name=p.name(),
                    state="active" if active else "inactive",
                    autostart=bool(p.autostart()),
                    path=path,
                    capacity_gb=round(info[1] / (1024 ** 3), 2),
                    allocation_gb=round(info[2] / (1024 ** 3), 2),
                    available_gb=round(info[3] / (1024 ** 3), 2),
                    volumes=vols,
                )
            )
        return pools

    def create_volume(self, pool_name: str, req: VolumeCreateRequest) -> StoragePoolInfo:
        self._ensure_conn()
        pool = self.conn.storagePoolLookupByName(pool_name)
        vol_name = req.name
        if not (vol_name.endswith(".qcow2") or vol_name.endswith(".img") or vol_name.endswith(".raw")):
            vol_name = f"{vol_name}.{req.format}"
        cap_bytes = int(req.size_gb * (1024 ** 3))
        vol_xml = f"""
        <volume>
          <name>{vol_name}</name>
          <capacity unit='bytes'>{cap_bytes}</capacity>
          <target>
            <format type='{req.format}'/>
          </target>
        </volume>
        """
        pool.createXML(vol_xml, 0)
        pool.refresh(0)
        return next(p for p in self.list_storage_pools() if p.name == pool_name)

    def delete_volume(self, pool_name: str, vol_name: str) -> dict:
        self._ensure_conn()
        pool = self.conn.storagePoolLookupByName(pool_name)
        vol = pool.storageVolLookupByName(vol_name)
        vol.delete(0)
        pool.refresh(0)
        return {"deleted": vol_name, "pool": pool_name}

    def create_storage_pool(self, req: StoragePoolCreateRequest) -> StoragePoolInfo:
        self._ensure_conn()
        os.makedirs(req.path, exist_ok=True)
        pool_xml = f"""
        <pool type='dir'>
          <name>{req.name}</name>
          <target>
            <path>{req.path}</path>
          </target>
        </pool>
        """
        pool = self.conn.storagePoolDefineXML(pool_xml, 0)
        try:
            pool.build(0)
        except Exception:
            pass
        pool.setAutostart(1 if req.autostart else 0)
        if not pool.isActive():
            pool.create(0)
        return next(p for p in self.list_storage_pools() if p.name == req.name)

    def storage_pool_action(self, pool_name: str, action: str) -> StoragePoolInfo:
        self._ensure_conn()
        pool = self.conn.storagePoolLookupByName(pool_name)
        if action == "start":
            if not pool.isActive():
                pool.create(0)
        elif action == "stop":
            if pool.isActive():
                pool.destroy()
        elif action == "refresh":
            if pool.isActive():
                pool.refresh(0)
        elif action == "autostart_on":
            pool.setAutostart(1)
        elif action == "autostart_off":
            pool.setAutostart(0)
        else:
            raise ValueError(f"Aksi storage pool tidak dikenal: {action}")
        return next(p for p in self.list_storage_pools() if p.name == pool_name)

    def delete_storage_pool(self, pool_name: str) -> dict:
        self._ensure_conn()
        pool = self.conn.storagePoolLookupByName(pool_name)
        if pool.isActive():
            pool.destroy()
        pool.undefine()
        return {"deleted": pool_name}

    # ---------------- Host Virtual Networks ----------------
    def list_networks(self) -> List[VirtualNetworkInfo]:
        self._ensure_conn()
        nets: List[VirtualNetworkInfo] = []
        for n in self.conn.listAllNetworks():
            root = ET.fromstring(n.XMLDesc(0))
            br_el = root.find("./bridge")
            fwd_el = root.find("./forward")
            ip_el = root.find("./ip")
            dhcp_el = root.find("./ip/dhcp/range")
            subnet = None
            if ip_el is not None and ip_el.get("address"):
                subnet = f"{ip_el.get('address')}/{ip_el.get('netmask', '255.255.255.0')}"
            nets.append(
                VirtualNetworkInfo(
                    name=n.name(),
                    uuid=n.UUIDString(),
                    active=bool(n.isActive()),
                    autostart=bool(n.autostart()),
                    bridge=br_el.get("name") if br_el is not None else None,
                    forward_mode=fwd_el.get("mode", "isolated") if fwd_el is not None else "isolated",
                    subnet=subnet,
                    dhcp_start=dhcp_el.get("start") if dhcp_el is not None else None,
                    dhcp_end=dhcp_el.get("end") if dhcp_el is not None else None,
                )
            )
        return nets

    def network_action(self, net_name: str, action: str) -> VirtualNetworkInfo:
        self._ensure_conn()
        n = self.conn.networkLookupByName(net_name)
        if action == "start":
            if not n.isActive():
                n.create()
        elif action == "stop":
            if n.isActive():
                n.destroy()
        elif action == "autostart_on":
            n.setAutostart(1)
        elif action == "autostart_off":
            n.setAutostart(0)
        else:
            raise ValueError(f"Aksi network tidak dikenal: {action}")
        return next(x for x in self.list_networks() if x.name == net_name)

    def create_network(self, req: VirtualNetworkCreateRequest) -> VirtualNetworkInfo:
        self._ensure_conn()
        fwd_xml = "" if req.forward_mode == "isolated" else f"<forward mode='{req.forward_mode}'/>"
        dhcp_xml = ""
        if req.dhcp_enabled:
            dhcp_xml = f"<dhcp><range start='{req.dhcp_start}' end='{req.dhcp_end}'/></dhcp>"
        net_xml = f"""
        <network>
          <name>{req.name}</name>
          {fwd_xml}
          <bridge name='{req.bridge}' stp='on' delay='0'/>
          <ip address='{req.ip_address}' netmask='{req.netmask}'>
            {dhcp_xml}
          </ip>
        </network>
        """
        n = self.conn.networkDefineXML(net_xml)
        n.setAutostart(1 if req.autostart else 0)
        n.create()
        return next(x for x in self.list_networks() if x.name == req.name)

    def delete_network(self, net_name: str) -> dict:
        self._ensure_conn()
        n = self.conn.networkLookupByName(net_name)
        if n.isActive():
            n.destroy()
        n.undefine()
        return {"deleted": net_name}

    # ---------------- VM Snapshots ----------------
    def list_snapshots(self, name: str) -> List[SnapshotInfo]:
        dom = self._get_domain(name)
        current_name = None
        try:
            cur = dom.snapshotCurrent(0)
            if cur is not None:
                current_name = cur.getName()
        except Exception:
            pass

        snaps: List[SnapshotInfo] = []
        for s in dom.listAllSnapshots(0):
            root = ET.fromstring(s.getXMLDesc(0))
            sname = s.getName()
            desc_el = root.find("./description")
            state_el = root.find("./state")
            ctime_el = root.find("./creationTime")
            snaps.append(
                SnapshotInfo(
                    name=sname,
                    description=(desc_el.text or "").strip() if desc_el is not None else "",
                    state=(state_el.text or "shutoff").strip() if state_el is not None else "shutoff",
                    created_at=int(ctime_el.text) if (ctime_el is not None and ctime_el.text and ctime_el.text.isdigit()) else 0,
                    is_current=(sname == current_name),
                )
            )
        snaps.sort(key=lambda x: x.created_at, reverse=True)
        return snaps

    def create_snapshot(self, name: str, req: SnapshotCreateRequest) -> SnapshotInfo:
        dom = self._get_domain(name)
        desc_xml = f"<description>{req.description}</description>" if req.description else ""
        snap_xml = f"""
        <domainsnapshot>
          <name>{req.name}</name>
          {desc_xml}
        </domainsnapshot>
        """
        dom.snapshotCreateXML(snap_xml, 0)
        snaps = self.list_snapshots(name)
        return next(s for s in snaps if s.name == req.name)

    def revert_snapshot(self, name: str, snap_name: str) -> VmDetail:
        dom = self._get_domain(name)
        snap = dom.snapshotLookupByName(snap_name, 0)
        dom.revertToSnapshot(snap, 0)
        return self.get_vm(name)

    def delete_snapshot(self, name: str, snap_name: str) -> dict:
        dom = self._get_domain(name)
        snap = dom.snapshotLookupByName(snap_name, 0)
        snap.delete(0)
        return {"deleted": snap_name, "vm": name}

    # ---------------- ISO Upload Helpers ----------------
    def get_pool_target_path(self, pool_name: str) -> str:
        self._ensure_conn()
        pool = self.conn.storagePoolLookupByName(pool_name)
        root = ET.fromstring(pool.XMLDesc(0))
        path_el = root.find("./target/path")
        if path_el is None or not path_el.text:
            raise ValueError(f"Storage pool '{pool_name}' tidak memiliki direktori target")
        return path_el.text

    def refresh_pool(self, pool_name: str) -> None:
        self._ensure_conn()
        pool = self.conn.storagePoolLookupByName(pool_name)
        try:
            pool.refresh(0)
        except Exception:
            pass

