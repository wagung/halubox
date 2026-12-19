# Build binary RPM v3.0 package (.rpm) langsung di Windows PowerShell
# Menghasilkan halubox-1.1.0-1.el9.noarch.rpm & .sha256 untuk Rocky Linux / AlmaLinux / RHEL 9.

$ErrorActionPreference = "Stop"

$PkgName = "halubox"
$Version = "1.1.0"
$Release = "1.el9"
$Arch = "noarch"
$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$OutRpm = Join-Path $RootDir "${PkgName}-${Version}-${Release}.${Arch}.rpm"
$OutSha = "${OutRpm}.sha256"

$UnixNow = [uint32]([DateTimeOffset]::UtcNow.ToUnixTimeSeconds())
$TextExts = @(".py", ".html", ".css", ".js", ".json", ".txt", ".md", ".sh", ".svg")

function Convert-ToLfBytes([string]$FilePath) {
    $bytes = [System.IO.File]::ReadAllBytes($FilePath)
    $text = [System.Text.Encoding]::UTF8.GetString($bytes)
    $lf = $text.Replace("`r`n", "`n").Replace("`r", "`n")
    return [System.Text.Encoding]::UTF8.GetBytes($lf)
}

function Write-BE16([System.IO.Stream]$s, [uint16]$v) {
    $s.WriteByte([byte](($v -shr 8) -band 0xFF))
    $s.WriteByte([byte]($v -band 0xFF))
}

function Write-BE32([System.IO.Stream]$s, [uint32]$v) {
    $s.WriteByte([byte](($v -shr 24) -band 0xFF))
    $s.WriteByte([byte](($v -shr 16) -band 0xFF))
    $s.WriteByte([byte](($v -shr 8) -band 0xFF))
    $s.WriteByte([byte]($v -band 0xFF))
}

function Get-Sha256Hex([byte[]]$Data) {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $h = $sha.ComputeHash($Data)
        return ([BitConverter]::ToString($h) -replace "-", "").ToLower()
    } finally { $sha.Dispose() }
}

function Get-Sha1Hex([byte[]]$Data) {
    $sha = [System.Security.Cryptography.SHA1]::Create()
    try {
        $h = $sha.ComputeHash($Data)
        return ([BitConverter]::ToString($h) -replace "-", "").ToLower()
    } finally { $sha.Dispose() }
}

function Get-Md5Bytes([byte[]]$Data) {
    $md5 = [System.Security.Cryptography.MD5]::Create()
    try { return $md5.ComputeHash($Data) } finally { $md5.Dispose() }
}

# Build RPM Header block (entries must be sorted by Tag ascending)
# Types: 3=INT16, 4=INT32, 6=STRING, 7=BIN, 8=STRING_ARRAY, 9=I18NSTRING
function New-RpmHeader([array]$Entries, [bool]$PadTo8 = $false) {
    $sorted = $Entries | Sort-Object { $_.Tag }
    $store = New-Object System.IO.MemoryStream
    $index = New-Object System.IO.MemoryStream

    foreach ($e in $sorted) {
        $type = [uint32]$e.Type
        # Alignment for INT16 (2) and INT32 (4)
        if ($type -eq 3 -and ($store.Length % 2) -ne 0) { $store.WriteByte(0) }
        elseif ($type -eq 4 -and ($store.Length % 4) -ne 0) {
            while (($store.Length % 4) -ne 0) { $store.WriteByte(0) }
        }

        $offset = [uint32]$store.Length
        $count = [uint32]0

        switch ($type) {
            3 { # INT16 array
                $vals = @($e.Value)
                $count = [uint32]$vals.Count
                foreach ($v in $vals) { Write-BE16 $store ([uint16]$v) }
            }
            4 { # INT32 array
                $vals = @($e.Value)
                $count = [uint32]$vals.Count
                foreach ($v in $vals) { Write-BE32 $store ([uint32]$v) }
            }
            6 { # STRING
                $b = [System.Text.Encoding]::UTF8.GetBytes([string]$e.Value)
                $store.Write($b, 0, $b.Length)
                $store.WriteByte(0)
                $count = 1
            }
            7 { # BIN
                [byte[]]$b = $e.Value
                $store.Write($b, 0, $b.Length)
                $count = [uint32]$b.Length
            }
            8 { # STRING_ARRAY
                $vals = @($e.Value)
                $count = [uint32]$vals.Count
                foreach ($s in $vals) {
                    $b = [System.Text.Encoding]::UTF8.GetBytes([string]$s)
                    $store.Write($b, 0, $b.Length)
                    $store.WriteByte(0)
                }
            }
            9 { # I18NSTRING
                $b = [System.Text.Encoding]::UTF8.GetBytes([string]$e.Value)
                $store.Write($b, 0, $b.Length)
                $store.WriteByte(0)
                $count = 1
            }
        }

        Write-BE32 $index ([uint32]$e.Tag)
        Write-BE32 $index $type
        Write-BE32 $index $offset
        Write-BE32 $index $count
    }

    $idxBytes = $index.ToArray()
    $strBytes = $store.ToArray()
    $index.Dispose()
    $store.Dispose()

    $out = New-Object System.IO.MemoryStream
    # Magic: 8e ad e8 01 00 00 00 00
    $out.Write([byte[]]@(0x8e, 0xad, 0xe8, 0x01, 0x00, 0x00, 0x00, 0x00), 0, 8)
    Write-BE32 $out ([uint32]$sorted.Count)
    Write-BE32 $out ([uint32]$strBytes.Length)
    $out.Write($idxBytes, 0, $idxBytes.Length)
    $out.Write($strBytes, 0, $strBytes.Length)
    if ($PadTo8) {
        while (($out.Length % 8) -ne 0) { $out.WriteByte(0) }
    }
    $res = $out.ToArray()
    $out.Dispose()
    return $res
}

function Add-CpioEntry([System.IO.Stream]$s, [string]$Path, [byte[]]$Data, [uint32]$Mode, [uint32]$Inode, [uint32]$Mtime) {
    $nameBytes = [System.Text.Encoding]::UTF8.GetBytes($Path + "`0")
    $size = if (($Mode -band 0xF000) -eq 0x4000) { [uint32]0 } else { [uint32]$Data.Length }
    $nlink = if (($Mode -band 0xF000) -eq 0x4000) { [uint32]2 } else { [uint32]1 }
    $hdr = "070701" +
           ("{0:x8}" -f $Inode) +
           ("{0:x8}" -f $Mode) +
           "00000000" + "00000000" +
           ("{0:x8}" -f $nlink) +
           ("{0:x8}" -f $Mtime) +
           ("{0:x8}" -f $size) +
           "00000000" + "00000000" + "00000000" + "00000000" +
           ("{0:x8}" -f $nameBytes.Length) +
           "00000000"
    $hdrBytes = [System.Text.Encoding]::ASCII.GetBytes($hdr)
    $s.Write($hdrBytes, 0, $hdrBytes.Length)
    $s.Write($nameBytes, 0, $nameBytes.Length)
    while (($s.Length % 4) -ne 0) { $s.WriteByte(0) }
    if ($size -gt 0) {
        $s.Write($Data, 0, $Data.Length)
        while (($s.Length % 4) -ne 0) { $s.WriteByte(0) }
    }
}

# 1. Kumpulkan file paket (FHS RHEL/Rocky/AlmaLinux)
$entries = @()

# Regular files
foreach ($sub in @("backend", "static")) {
    $base = Join-Path $RootDir $sub
    Get-ChildItem -Path $base -Recurse -File | Where-Object {
        $_.FullName -notmatch "__pycache__" -and $_.Extension -ne ".pyc"
    } | ForEach-Object {
        $rel = $_.FullName.Substring($RootDir.Length + 1).Replace("\", "/")
        $isText = $TextExts -contains $_.Extension.ToLower()
        $b = if ($isText) { Convert-ToLfBytes $_.FullName } else { [System.IO.File]::ReadAllBytes($_.FullName) }
        $entries += @{ Path = "/usr/share/halubox/$rel"; Bytes = $b; Mode = [uint16]0x81A4; Flags = [uint32]0 } # 0100644
    }
}

$entries += @{ Path = "/usr/share/halubox/requirements.txt"; Bytes = (Convert-ToLfBytes (Join-Path $RootDir "requirements.txt")); Mode = [uint16]0x81A4; Flags = [uint32]0 }
$entries += @{ Path = "/usr/bin/halubox"; Bytes = (Convert-ToLfBytes (Join-Path $RootDir "bin\halubox")); Mode = [uint16]0x81ED; Flags = [uint32]0 } # 0100755
$entries += @{ Path = "/etc/sysconfig/halubox"; Bytes = (Convert-ToLfBytes (Join-Path $RootDir "packaging\halubox.default")); Mode = [uint16]0x81A4; Flags = [uint32]17 } # CONFIG|NOREPLACE
$entries += @{ Path = "/usr/lib/systemd/system/halubox.service"; Bytes = (Convert-ToLfBytes (Join-Path $RootDir "rpm\halubox.service")); Mode = [uint16]0x81A4; Flags = [uint32]0 }
$entries += @{ Path = "/usr/share/man/man1/halubox.1"; Bytes = (Convert-ToLfBytes (Join-Path $RootDir "man\halubox.1")); Mode = [uint16]0x81A4; Flags = [uint32]2 } # DOC
$entries += @{ Path = "/usr/share/licenses/halubox/LICENSE"; Bytes = (Convert-ToLfBytes (Join-Path $RootDir "LICENSE")); Mode = [uint16]0x81A4; Flags = [uint32]128 } # LICENSE
$entries += @{ Path = "/usr/share/doc/halubox/README.md"; Bytes = (Convert-ToLfBytes (Join-Path $RootDir "README.md")); Mode = [uint16]0x81A4; Flags = [uint32]2 } # DOC

# Owned directories
$ownedDirs = @(
    @{ Path = "/usr/share/halubox"; Mode = [uint16]0x41ED },
    @{ Path = "/usr/share/halubox/backend"; Mode = [uint16]0x41ED },
    @{ Path = "/usr/share/halubox/static"; Mode = [uint16]0x41ED },
    @{ Path = "/usr/share/halubox/static/css"; Mode = [uint16]0x41ED },
    @{ Path = "/usr/share/halubox/static/img"; Mode = [uint16]0x41ED },
    @{ Path = "/usr/share/halubox/static/js"; Mode = [uint16]0x41ED },
    @{ Path = "/usr/share/licenses/halubox"; Mode = [uint16]0x41ED },
    @{ Path = "/usr/share/doc/halubox"; Mode = [uint16]0x41ED },
    @{ Path = "/var/lib/halubox"; Mode = [uint16]0x41E8 } # 040750
)
foreach ($d in $ownedDirs) {
    $entries += @{ Path = $d.Path; Bytes = [byte[]]@(); Mode = $d.Mode; Flags = [uint32]0 }
}

$entries = $entries | Sort-Object { $_.Path }

# 2. Build CPIO (SVR4 newc) + Gzip payload
$cpioMem = New-Object System.IO.MemoryStream
$inode = [uint32]1
foreach ($e in $entries) {
    Add-CpioEntry -s $cpioMem -Path ("." + $e.Path) -Data $e.Bytes -Mode ([uint32]$e.Mode) -Inode $inode -Mtime $UnixNow
    $inode++
}
Add-CpioEntry -s $cpioMem -Path "TRAILER!!!" -Data ([byte[]]@()) -Mode 0 -Inode 0 -Mtime 0
$cpioBytes = $cpioMem.ToArray()
$cpioMem.Dispose()

$gzMem = New-Object System.IO.MemoryStream
$gz = New-Object System.IO.Compression.GzipStream($gzMem, [System.IO.Compression.CompressionLevel]::Optimal, $true)
$gz.Write($cpioBytes, 0, $cpioBytes.Length)
$gz.Dispose()
$payloadBytes = $gzMem.ToArray()
$gzMem.Dispose()

# 3. Build file metadata arrays for Main Header
$dirMap = @{}
$dirList = New-Object System.Collections.Generic.List[string]
$baseNames = New-Object System.Collections.Generic.List[string]
$dirIndexes = New-Object System.Collections.Generic.List[uint32]
$fileSizes = New-Object System.Collections.Generic.List[uint32]
$fileModes = New-Object System.Collections.Generic.List[uint16]
$fileRdevs = New-Object System.Collections.Generic.List[uint16]
$fileMtimes = New-Object System.Collections.Generic.List[uint32]
$fileDigests = New-Object System.Collections.Generic.List[string]
$fileLinktos = New-Object System.Collections.Generic.List[string]
$fileFlags = New-Object System.Collections.Generic.List[uint32]
$fileUsers = New-Object System.Collections.Generic.List[string]
$fileGroups = New-Object System.Collections.Generic.List[string]
$totalSize = [uint32]0

foreach ($e in $entries) {
    $idx = $e.Path.LastIndexOf("/")
    $dir = $e.Path.Substring(0, $idx + 1)
    $bn = $e.Path.Substring($idx + 1)
    if (-not $dirMap.ContainsKey($dir)) {
        $dirMap[$dir] = [uint32]$dirList.Count
        $dirList.Add($dir)
    }
    $dirIndexes.Add($dirMap[$dir])
    $baseNames.Add($bn)
    $isDir = (($e.Mode -band 0xF000) -eq 0x4000)
    $sz = if ($isDir) { [uint32]0 } else { [uint32]$e.Bytes.Length }
    $totalSize += $sz
    $fileSizes.Add($sz)
    $fileModes.Add($e.Mode)
    $fileRdevs.Add([uint16]0)
    $fileMtimes.Add($UnixNow)
    $fileDigests.Add($(if ($isDir) { "" } else { Get-Sha256Hex $e.Bytes }))
    $fileLinktos.Add("")
    $fileFlags.Add($e.Flags)
    $fileUsers.Add("root")
    $fileGroups.Add("root")
}

# Scriptlets
$postin = @"
mkdir -p /var/lib/halubox
chmod 0750 /var/lib/halubox
if ! python3 -c "import fastapi, uvicorn, multipart" >/dev/null 2>&1; then
  if [ ! -x "/usr/share/halubox/.venv/bin/python3" ]; then
    python3 -m venv --system-site-packages /usr/share/halubox/.venv >/dev/null 2>&1 || true
  fi
  if [ -x "/usr/share/halubox/.venv/bin/pip" ]; then
    /usr/share/halubox/.venv/bin/pip install --quiet --no-input "fastapi>=0.115.0" "uvicorn[standard]>=0.30.0" "pydantic>=2.8.0" "python-multipart>=0.0.9" >/dev/null 2>&1 || true
  fi
fi
if [ -d /run/systemd/system ]; then
  systemctl daemon-reload >/dev/null 2>&1 || true
  systemctl enable --now libvirtd.socket >/dev/null 2>&1 || true
  systemctl enable --now libvirtd.service >/dev/null 2>&1 || true
  systemctl enable --now halubox.service >/dev/null 2>&1 || true
fi
"@.Replace("`r`n", "`n")

$preun = @"
if [ "`$1" -eq 0 ] && [ -d /run/systemd/system ]; then
  systemctl stop halubox.service >/dev/null 2>&1 || true
  systemctl disable halubox.service >/dev/null 2>&1 || true
fi
"@.Replace("`r`n", "`n")

$postun = @"
if [ -d /run/systemd/system ]; then
  systemctl daemon-reload >/dev/null 2>&1 || true
  if [ "`$1" -ge 1 ]; then
    systemctl try-restart halubox.service >/dev/null 2>&1 || true
  fi
fi
if [ "`$1" -eq 0 ]; then
  rm -rf /usr/share/halubox/.venv >/dev/null 2>&1 || true
fi
"@.Replace("`r`n", "`n")

$reqNames = @("python3", "python3-pip", "python3-libvirt", "python3-psutil", "libvirt-daemon-kvm", "libvirt-client", "qemu-img", "systemd")
$reqFlags = @([uint32]0, [uint32]0, [uint32]0, [uint32]0, [uint32]0, [uint32]0, [uint32]0, [uint32]0)
$reqVers  = @("", "", "", "", "", "", "", "")

$desc = @"
HaluBox is a Simple KVM Web-Based Manager for KVM/QEMU hypervisors powered
by libvirt, featuring embedded VNC (noVNC) and Serial web consoles,
CPU/memory/storage/network configuration, Windows 10/11 & OS X x86/ARM
QEMU TCG presets, .ova import, VM snapshots, browser ISO upload,
multi-node cluster & VM migration, and JWT user management.
"@.Replace("`r`n", "`n")

$mainHeader = New-RpmHeader -Entries @(
    @{ Tag = 1000; Type = 6; Value = $PkgName },                        # NAME
    @{ Tag = 1001; Type = 6; Value = $Version },                        # VERSION
    @{ Tag = 1002; Type = 6; Value = $Release },                        # RELEASE
    @{ Tag = 1004; Type = 9; Value = "Simple KVM Web-Based Manager" },  # SUMMARY
    @{ Tag = 1005; Type = 9; Value = $desc },                           # DESCRIPTION
    @{ Tag = 1006; Type = 4; Value = @($UnixNow) },                     # BUILDTIME
    @{ Tag = 1007; Type = 6; Value = "planetkode-builder" },            # BUILDHOST
    @{ Tag = 1009; Type = 4; Value = @($totalSize) },                   # SIZE
    @{ Tag = 1014; Type = 6; Value = "MIT" },                           # LICENSE
    @{ Tag = 1015; Type = 6; Value = "PlanetKode <wagungs@gmail.com>" },# PACKAGER
    @{ Tag = 1016; Type = 9; Value = "Applications/System" },           # GROUP
    @{ Tag = 1020; Type = 6; Value = "https://planetkode.com" },        # URL
    @{ Tag = 1021; Type = 6; Value = "linux" },                         # OS
    @{ Tag = 1022; Type = 6; Value = $Arch },                           # ARCH
    @{ Tag = 1024; Type = 6; Value = $postin },                         # POSTIN
    @{ Tag = 1025; Type = 6; Value = $preun },                          # PREUN
    @{ Tag = 1026; Type = 6; Value = $postun },                         # POSTUN
    @{ Tag = 1028; Type = 4; Value = $fileSizes.ToArray() },            # FILESIZES
    @{ Tag = 1030; Type = 3; Value = $fileModes.ToArray() },            # FILEMODES
    @{ Tag = 1033; Type = 3; Value = $fileRdevs.ToArray() },            # FILERDEVS
    @{ Tag = 1034; Type = 4; Value = $fileMtimes.ToArray() },           # FILEMTIMES
    @{ Tag = 1035; Type = 8; Value = $fileDigests.ToArray() },          # FILEDIGESTS
    @{ Tag = 1036; Type = 8; Value = $fileLinktos.ToArray() },          # FILELINKTOS
    @{ Tag = 1037; Type = 4; Value = $fileFlags.ToArray() },            # FILEFLAGS
    @{ Tag = 1039; Type = 8; Value = $fileUsers.ToArray() },            # FILEUSERNAME
    @{ Tag = 1040; Type = 8; Value = $fileGroups.ToArray() },           # FILEGROUPNAME
    @{ Tag = 1047; Type = 8; Value = @($PkgName) },                     # PROVIDENAME
    @{ Tag = 1048; Type = 4; Value = $reqFlags },                       # REQUIREFLAGS
    @{ Tag = 1049; Type = 8; Value = $reqNames },                       # REQUIRENAME
    @{ Tag = 1050; Type = 8; Value = $reqVers },                        # REQUIREVERSION
    @{ Tag = 1086; Type = 6; Value = "/bin/sh" },                       # POSTINPROG
    @{ Tag = 1087; Type = 6; Value = "/bin/sh" },                       # PREUNPROG
    @{ Tag = 1088; Type = 6; Value = "/bin/sh" },                       # POSTUNPROG
    @{ Tag = 1112; Type = 4; Value = @([uint32]8) },                    # PROVIDEFLAGS (EQUAL)
    @{ Tag = 1113; Type = 8; Value = @("${Version}-${Release}") },      # PROVIDEVERSION
    @{ Tag = 1116; Type = 4; Value = $dirIndexes.ToArray() },           # DIRINDEXES
    @{ Tag = 1117; Type = 8; Value = $baseNames.ToArray() },            # BASENAMES
    @{ Tag = 1118; Type = 8; Value = $dirList.ToArray() },              # DIRNAMES
    @{ Tag = 1124; Type = 6; Value = "cpio" },                          # PAYLOADFORMAT
    @{ Tag = 1125; Type = 6; Value = "gzip" },                          # PAYLOADCOMPRESSOR
    @{ Tag = 1126; Type = 6; Value = "9" },                             # PAYLOADFLAGS
    @{ Tag = 5011; Type = 4; Value = @([uint32]8) }                     # FILEDIGESTALGO (SHA256)
) -PadTo8 $false

# 4. Build Signature Header (padded to 8-byte boundary)
$headerAndPayload = New-Object byte[] ($mainHeader.Length + $payloadBytes.Length)
[Array]::Copy($mainHeader, 0, $headerAndPayload, 0, $mainHeader.Length)
[Array]::Copy($payloadBytes, 0, $headerAndPayload, $mainHeader.Length, $payloadBytes.Length)

$sigHeader = New-RpmHeader -Entries @(
    @{ Tag = 269;  Type = 6; Value = (Get-Sha1Hex $mainHeader) },              # RPMSIGTAG_SHA1
    @{ Tag = 1000; Type = 4; Value = @([uint32]$headerAndPayload.Length) },    # RPMSIGTAG_SIZE
    @{ Tag = 1004; Type = 7; Value = (Get-Md5Bytes $headerAndPayload) },       # RPMSIGTAG_MD5
    @{ Tag = 1007; Type = 4; Value = @([uint32]$cpioBytes.Length) }            # RPMSIGTAG_PAYLOADSIZE
) -PadTo8 $true

# 5. Build 96-byte RPM Lead
$lead = New-Object byte[] 96
$lead[0] = 0xed; $lead[1] = 0xab; $lead[2] = 0xee; $lead[3] = 0xdb # magic
$lead[4] = 3; $lead[5] = 0                                         # RPM v3.0
$lead[6] = 0; $lead[7] = 0                                         # type: binary
$lead[8] = 0; $lead[9] = 1                                         # arch: noarch
$nv = [System.Text.Encoding]::ASCII.GetBytes("${PkgName}-${Version}-${Release}")
[Array]::Copy($nv, 0, $lead, 10, [Math]::Min($nv.Length, 65))
$lead[76] = 0; $lead[77] = 1                                       # os: Linux
$lead[78] = 0; $lead[79] = 5                                       # sigtype: Header

# 6. Write final .rpm file
$fs = [System.IO.File]::Open($OutRpm, [System.IO.FileMode]::Create, [System.IO.FileAccess]::Write)
try {
    $fs.Write($lead, 0, $lead.Length)
    $fs.Write($sigHeader, 0, $sigHeader.Length)
    $fs.Write($mainHeader, 0, $mainHeader.Length)
    $fs.Write($payloadBytes, 0, $payloadBytes.Length)
} finally { $fs.Dispose() }

$hash = (Get-FileHash -Path $OutRpm -Algorithm SHA256).Hash.ToLower()
$fileNameOnly = [System.IO.Path]::GetFileName($OutRpm)
Set-Content -Path $OutSha -Value "$hash  $fileNameOnly" -Encoding ASCII

Write-Host "Berhasil membangun paket RPM: $OutRpm"
Write-Host "SHA256: $hash"
