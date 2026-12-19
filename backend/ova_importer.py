import gzip
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class OvfMetadata:
    name: str = "imported-ova-vm"
    os_hint: str = "Imported OVA Appliance"
    vcpus: int = 2
    memory_mb: int = 2048
    disk_files: List[str] = field(default_factory=list)


def _local_tag(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _safe_extract_tar(ova_path: str, dest_dir: str) -> List[str]:
    extracted: List[str] = []
    dest_real = os.path.realpath(dest_dir)
    with tarfile.open(ova_path, "r:*") as tf:
        for member in tf.getmembers():
            if not member.isfile():
                continue
            member_name = os.path.basename(member.name)
            if not member_name:
                continue
            target_path = os.path.realpath(os.path.join(dest_real, member_name))
            if not target_path.startswith(dest_real + os.sep):
                raise ValueError(f"Path tidak valid di dalam arsip OVA: {member.name}")
            src = tf.extractfile(member)
            if src is None:
                continue
            with src, open(target_path, "wb") as out_f:
                shutil.copyfileobj(src, out_f, length=1024 * 1024)
            extracted.append(target_path)
    return extracted


def _parse_ovf(ovf_path: str, extracted_files: List[str]) -> OvfMetadata:
    meta = OvfMetadata()
    by_basename = {os.path.basename(p).lower(): p for p in extracted_files}

    try:
        tree = ET.parse(ovf_path)
        root = tree.getroot()
    except Exception:
        # Fallback: just pick any disk files found in archive
        meta.disk_files = [
            p for p in extracted_files
            if p.lower().endswith((".vmdk", ".vmdk.gz", ".qcow2", ".vhd", ".vhdx", ".img", ".raw"))
        ]
        return meta

    # 1. File references (<References><File ovf:id="..." ovf:href="..."/>)
    file_refs = {}
    for el in root.iter():
        if _local_tag(el.tag) == "File":
            fid = None
            href = None
            for k, v in el.attrib.items():
                lk = _local_tag(k)
                if lk == "id":
                    fid = v
                elif lk == "href":
                    href = v
            if fid and href:
                file_refs[fid] = os.path.basename(href)

    # 2. VirtualSystem name & OS hint
    for el in root.iter():
        lt = _local_tag(el.tag)
        if lt == "VirtualSystem":
            for k, v in el.attrib.items():
                if _local_tag(k) == "id" and v.strip():
                    meta.name = v.strip()
            for child in el:
                if _local_tag(child.tag) == "Name" and child.text and child.text.strip():
                    meta.name = child.text.strip()
        elif lt == "OperatingSystemSection":
            for child in el:
                if _local_tag(child.tag) == "Description" and child.text and child.text.strip():
                    meta.os_hint = child.text.strip()

    # 3. Hardware items: ResourceType 3 = CPU, 4 = Memory
    for el in root.iter():
        if _local_tag(el.tag) == "Item":
            res_type = None
            qty = None
            units = ""
            for child in el:
                ct = _local_tag(child.tag)
                txt = (child.text or "").strip()
                if ct == "ResourceType":
                    res_type = txt
                elif ct == "VirtualQuantity" and txt.isdigit():
                    qty = int(txt)
                elif ct == "AllocationUnits":
                    units = txt.lower()
            if res_type == "3" and qty and qty >= 1:
                meta.vcpus = min(128, qty)
            elif res_type == "4" and qty and qty >= 128:
                if "giga" in units or units == "gb":
                    meta.memory_mb = min(524288, qty * 1024)
                elif "kilo" in units or units == "kb":
                    meta.memory_mb = max(256, qty // 1024)
                else:
                    meta.memory_mb = min(524288, qty)

    # 4. Ordered disk list from <DiskSection><Disk ovf:fileRef="..."/>
    ordered_disks: List[str] = []
    for el in root.iter():
        if _local_tag(el.tag) == "Disk":
            for k, v in el.attrib.items():
                if _local_tag(k) == "fileRef" and v in file_refs:
                    fname = file_refs[v].lower()
                    if fname in by_basename and by_basename[fname] not in ordered_disks:
                        ordered_disks.append(by_basename[fname])

    if not ordered_disks:
        ordered_disks = [
            p for p in extracted_files
            if p.lower().endswith((".vmdk", ".vmdk.gz", ".qcow2", ".vhd", ".vhdx", ".img", ".raw"))
        ]
    meta.disk_files = ordered_disks
    return meta


def extract_and_convert_ova(
    ova_path: str,
    pool_path: str,
    override_name: Optional[str] = None,
    convert_disks: bool = True,
) -> tuple[OvfMetadata, List[str]]:
    """
    Extract an .ova archive, parse its .ovf metadata, and convert embedded disks
    (VMDK/VHD/etc.) to QCOW2 inside `pool_path`.
    Returns (OvfMetadata, list_of_converted_qcow2_paths).
    """
    if not os.path.exists(ova_path):
        raise FileNotFoundError(f"File OVA tidak ditemukan: {ova_path}")

    tmpdir = tempfile.mkdtemp(prefix="halubox-ova-")
    try:
        extracted = _safe_extract_tar(ova_path, tmpdir)
        ovf_file = next((p for p in extracted if p.lower().endswith(".ovf")), None)
        if ovf_file:
            meta = _parse_ovf(ovf_file, extracted)
        else:
            meta = OvfMetadata(
                name=os.path.splitext(os.path.basename(ova_path))[0],
                disk_files=[
                    p for p in extracted
                    if p.lower().endswith((".vmdk", ".vmdk.gz", ".qcow2", ".vhd", ".vhdx", ".img", ".raw"))
                ],
            )

        if override_name and override_name.strip():
            meta.name = re.sub(r"\s+", " ", override_name.strip())

        if not meta.disk_files:
            raise ValueError("Tidak ditemukan file disk virtual (.vmdk / .qcow2 / .vhd) di dalam file .ova")

        safe_stem = re.sub(r"[^a-zA-Z0-9._-]+", "_", meta.name.strip()).strip("_") or "ova-vm"
        converted_paths: List[str] = []

        if convert_disks:
            os.makedirs(pool_path, exist_ok=True)
            for idx, src_disk in enumerate(meta.disk_files):
                work_disk = src_disk
                if src_disk.lower().endswith(".gz"):
                    unpacked = src_disk[:-3]
                    with gzip.open(src_disk, "rb") as gz_in, open(unpacked, "wb") as raw_out:
                        shutil.copyfileobj(gz_in, raw_out, length=1024 * 1024)
                    work_disk = unpacked

                suffix = "" if idx == 0 else f"-disk{idx + 1}"
                dest_path = os.path.join(pool_path, f"{safe_stem}{suffix}.qcow2")
                # Avoid clobbering an existing unrelated file
                counter = 1
                while os.path.exists(dest_path):
                    dest_path = os.path.join(pool_path, f"{safe_stem}{suffix}-{counter}.qcow2")
                    counter += 1

                subprocess.check_call(
                    ["qemu-img", "convert", "-O", "qcow2", work_disk, dest_path],
                    stderr=subprocess.STDOUT,
                )
                converted_paths.append(dest_path)
        else:
            # Demo mode: compute virtual destination paths without running qemu-img
            for idx, _src_disk in enumerate(meta.disk_files):
                suffix = "" if idx == 0 else f"-disk{idx + 1}"
                converted_paths.append(f"{pool_path}/{safe_stem}{suffix}.qcow2")

        return meta, converted_paths
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
