# Build binary Debian package (.deb) langsung di Windows PowerShell
# Menghasilkan halubox_1.1.0-1_all.deb & .sha256 tanpa perlu Linux/WSL.

$ErrorActionPreference = "Stop"

$PkgName = "halubox"
$Version = "1.1.0-1"
$Arch = "all"
$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$OutDeb = Join-Path $RootDir "${PkgName}_${Version}_${Arch}.deb"
$OutSha = "${OutDeb}.sha256"

function Convert-ToLfBytes([string]$FilePath) {
    $bytes = [System.IO.File]::ReadAllBytes($FilePath)
    $text = [System.Text.Encoding]::UTF8.GetString($bytes)
    $lf = $text.Replace("`r`n", "`n").Replace("`r", "`n")
    return [System.Text.Encoding]::UTF8.GetBytes($lf)
}

function Add-TarEntry {
    param(
        [System.IO.Stream]$Stream,
        [string]$TarPath,
        [byte[]]$Data,
        [string]$Mode = "0000644",
        [string]$TypeFlag = "0"
    )
    $header = New-Object byte[] 512
    $enc = [System.Text.Encoding]::ASCII

    $nameBytes = $enc.GetBytes($TarPath)
    if ($nameBytes.Length -gt 100) {
        throw "Tar path terlalu panjang (>100): $TarPath"
    }
    [Array]::Copy($nameBytes, 0, $header, 0, $nameBytes.Length)

    $modeBytes = $enc.GetBytes($Mode.PadLeft(7, '0') + "`0")
    [Array]::Copy($modeBytes, 0, $header, 100, 8)

    $uidBytes = $enc.GetBytes("0000000`0")
    [Array]::Copy($uidBytes, 0, $header, 108, 8)
    [Array]::Copy($uidBytes, 0, $header, 116, 8)

    $sizeVal = if ($TypeFlag -eq "5") { 0 } else { $Data.Length }
    $sizeOct = [Convert]::ToString($sizeVal, 8).PadLeft(11, '0') + "`0"
    [Array]::Copy($enc.GetBytes($sizeOct), 0, $header, 124, 12)

    $unixTime = [int64]([DateTimeOffset]::UtcNow.ToUnixTimeSeconds())
    $mtimeOct = [Convert]::ToString($unixTime, 8).PadLeft(11, '0') + "`0"
    [Array]::Copy($enc.GetBytes($mtimeOct), 0, $header, 136, 12)

    # Checksum placeholder: 8 spaces
    for ($i = 148; $i -lt 156; $i++) { $header[$i] = 32 }

    $header[156] = [byte][char]$TypeFlag
    [Array]::Copy($enc.GetBytes("ustar`0"), 0, $header, 257, 6)
    [Array]::Copy($enc.GetBytes("00"), 0, $header, 263, 2)
    [Array]::Copy($enc.GetBytes("root"), 0, $header, 265, 4)
    [Array]::Copy($enc.GetBytes("root"), 0, $header, 297, 4)

    $sum = 0
    foreach ($b in $header) { $sum += $b }
    $chkStr = [Convert]::ToString($sum, 8).PadLeft(6, '0') + "`0 "
    [Array]::Copy($enc.GetBytes($chkStr), 0, $header, 148, 8)

    $Stream.Write($header, 0, 512)
    if ($TypeFlag -ne "5" -and $Data.Length -gt 0) {
        $Stream.Write($Data, 0, $Data.Length)
        $rem = $Data.Length % 512
        if ($rem -ne 0) {
            $pad = New-Object byte[] (512 - $rem)
            $Stream.Write($pad, 0, $pad.Length)
        }
    }
}

function New-TarGzBytes([scriptblock]$Populate) {
    $tarMem = New-Object System.IO.MemoryStream
    & $Populate $tarMem
    $eof = New-Object byte[] 1024
    $tarMem.Write($eof, 0, 1024)
    $tarBytes = $tarMem.ToArray()
    $tarMem.Dispose()

    $gzMem = New-Object System.IO.MemoryStream
    $gz = New-Object System.IO.Compression.GzipStream($gzMem, [System.IO.Compression.CompressionLevel]::Optimal, $true)
    $gz.Write($tarBytes, 0, $tarBytes.Length)
    $gz.Dispose()
    $res = $gzMem.ToArray()
    $gzMem.Dispose()
    return $res
}

function Add-ArMember([System.IO.Stream]$Stream, [string]$Name, [byte[]]$Data) {
    $enc = [System.Text.Encoding]::ASCII
    $ts = [int64]([DateTimeOffset]::UtcNow.ToUnixTimeSeconds())
    $hdrStr = $Name.PadRight(16) +
              $ts.ToString().PadRight(12) +
              "0".PadRight(6) +
              "0".PadRight(6) +
              "100644".PadRight(8) +
              $Data.Length.ToString().PadRight(10) +
              "``" + "`n"
    $hdrBytes = $enc.GetBytes($hdrStr)
    $Stream.Write($hdrBytes, 0, $hdrBytes.Length)
    $Stream.Write($Data, 0, $Data.Length)
    if (($Data.Length % 2) -ne 0) {
        $Stream.WriteByte(10) # '\n' padding for odd sizes
    }
}

# 1. Kumpulkan file untuk data.tar.gz
$dataFiles = @()

# backend/ & static/ -> usr/share/halubox/
$textExts = @(".py", ".html", ".css", ".js", ".json", ".txt", ".md", ".sh", ".svg")
foreach ($sub in @("backend", "static")) {
    $base = Join-Path $RootDir $sub
    Get-ChildItem -Path $base -Recurse -File | Where-Object {
        $_.FullName -notmatch "__pycache__" -and $_.Extension -ne ".pyc"
    } | ForEach-Object {
        $rel = $_.FullName.Substring($RootDir.Length + 1).Replace("\", "/")
        $isText = $textExts -contains $_.Extension.ToLower()
        $fileBytes = if ($isText) { Convert-ToLfBytes $_.FullName } else { [System.IO.File]::ReadAllBytes($_.FullName) }
        $dataFiles += @{
            TarPath = "./usr/share/halubox/$rel"
            Bytes   = $fileBytes
            Mode    = "0000644"
        }
    }
}

# bin/halubox -> usr/bin/halubox (0755)
$dataFiles += @{
    TarPath = "./usr/bin/halubox"
    Bytes   = Convert-ToLfBytes (Join-Path $RootDir "bin\halubox")
    Mode    = "0000755"
}

# packaging/halubox.default -> etc/default/halubox
$dataFiles += @{
    TarPath = "./etc/default/halubox"
    Bytes   = Convert-ToLfBytes (Join-Path $RootDir "packaging\halubox.default")
    Mode    = "0000644"
}

# systemd unit -> lib/systemd/system/halubox.service
$dataFiles += @{
    TarPath = "./lib/systemd/system/halubox.service"
    Bytes   = Convert-ToLfBytes (Join-Path $RootDir "debian\halubox.service")
    Mode    = "0000644"
}

# manpage -> usr/share/man/man1/halubox.1
$dataFiles += @{
    TarPath = "./usr/share/man/man1/halubox.1"
    Bytes   = Convert-ToLfBytes (Join-Path $RootDir "man\halubox.1")
    Mode    = "0000644"
}

# copyright -> usr/share/doc/halubox/copyright
$dataFiles += @{
    TarPath = "./usr/share/doc/halubox/copyright"
    Bytes   = Convert-ToLfBytes (Join-Path $RootDir "debian\copyright")
    Mode    = "0000644"
}

$installedBytes = 0
foreach ($f in $dataFiles) { $installedBytes += $f.Bytes.Length }
$installedKb = [Math]::Max(1, [int][Math]::Ceiling($installedBytes / 1024.0))

# Build data.tar.gz
$dataTarGz = New-TarGzBytes {
    param($s)
    $dirs = @(
        "./etc/", "./etc/default/",
        "./lib/", "./lib/systemd/", "./lib/systemd/system/",
        "./usr/", "./usr/bin/",
        "./usr/share/", "./usr/share/halubox/",
        "./usr/share/halubox/backend/",
        "./usr/share/halubox/static/",
        "./usr/share/halubox/static/css/",
        "./usr/share/halubox/static/img/",
        "./usr/share/halubox/static/js/",
        "./usr/share/man/", "./usr/share/man/man1/",
        "./usr/share/doc/", "./usr/share/doc/halubox/",
        "./var/", "./var/lib/", "./var/lib/halubox/"
    )
    foreach ($d in $dirs) {
        Add-TarEntry -Stream $s -TarPath $d -Data @() -Mode "0000755" -TypeFlag "5"
    }
    foreach ($f in $dataFiles) {
        Add-TarEntry -Stream $s -TarPath $f.TarPath -Data $f.Bytes -Mode $f.Mode -TypeFlag "0"
    }
}

# 2. Build control.tar.gz
$controlText = @"
Package: $PkgName
Version: $Version
Architecture: $Arch
Maintainer: PlanetKode <wagungs@gmail.com>
Installed-Size: $installedKb
Section: admin
Priority: optional
Depends: python3 (>= 3.10), python3-fastapi, python3-uvicorn, python3-pydantic, python3-psutil, python3-multipart, python3-libvirt, python3-websockets, novnc, libvirt-daemon-system, libvirt-clients, qemu-utils
Recommends: qemu-kvm, qemu-system-x86, qemu-system-arm, ovmf, qemu-efi-aarch64, swtpm, swtpm-tools
Homepage: https://planetkode.com
Description: Simple KVM Web-Based Manager
 HaluBox is a Simple KVM Web-Based Manager for KVM/QEMU hypervisors powered
 by libvirt, including embedded VNC (noVNC) and Serial web consoles,
 CPU/memory/storage/network configuration, Windows KVM optimizations,
 OS X x86/ARM QEMU TCG support, VM snapshots, browser ISO upload,
 and JWT user management.
"@.Replace("`r`n", "`n") + "`n"

$conffilesText = "/etc/default/halubox`n"

$postinstBytes = Convert-ToLfBytes (Join-Path $RootDir "debian\postinst")
$prermBytes    = Convert-ToLfBytes (Join-Path $RootDir "debian\prerm")
$postrmBytes   = Convert-ToLfBytes (Join-Path $RootDir "debian\postrm")

# Replace #DEBHELPER# placeholder cleanly in standalone binary build
$postinstBytes = [System.Text.Encoding]::UTF8.GetBytes(([System.Text.Encoding]::UTF8.GetString($postinstBytes)).Replace("#DEBHELPER#", ""))
$prermBytes    = [System.Text.Encoding]::UTF8.GetBytes(([System.Text.Encoding]::UTF8.GetString($prermBytes)).Replace("#DEBHELPER#", ""))
$postrmBytes   = [System.Text.Encoding]::UTF8.GetBytes(([System.Text.Encoding]::UTF8.GetString($postrmBytes)).Replace("#DEBHELPER#", ""))

$controlTarGz = New-TarGzBytes {
    param($s)
    Add-TarEntry -Stream $s -TarPath "./control"   -Data ([System.Text.Encoding]::UTF8.GetBytes($controlText))   -Mode "0000644"
    Add-TarEntry -Stream $s -TarPath "./conffiles" -Data ([System.Text.Encoding]::UTF8.GetBytes($conffilesText)) -Mode "0000644"
    Add-TarEntry -Stream $s -TarPath "./postinst"  -Data $postinstBytes -Mode "0000755"
    Add-TarEntry -Stream $s -TarPath "./prerm"     -Data $prermBytes    -Mode "0000755"
    Add-TarEntry -Stream $s -TarPath "./postrm"    -Data $postrmBytes   -Mode "0000755"
}

# 3. Assemble .deb (ar archive)
$debBinaryBytes = [System.Text.Encoding]::ASCII.GetBytes("2.0`n")
$fs = [System.IO.File]::Open($OutDeb, [System.IO.FileMode]::Create, [System.IO.FileAccess]::Write)
try {
    $magic = [System.Text.Encoding]::ASCII.GetBytes("!<arch>`n")
    $fs.Write($magic, 0, $magic.Length)
    Add-ArMember -Stream $fs -Name "debian-binary"  -Data $debBinaryBytes
    Add-ArMember -Stream $fs -Name "control.tar.gz" -Data $controlTarGz
    Add-ArMember -Stream $fs -Name "data.tar.gz"    -Data $dataTarGz
} finally {
    $fs.Dispose()
}

$hash = (Get-FileHash -Path $OutDeb -Algorithm SHA256).Hash.ToLower()
$fileNameOnly = [System.IO.Path]::GetFileName($OutDeb)
Set-Content -Path $OutSha -Value "$hash  $fileNameOnly" -Encoding ASCII

Write-Host "Berhasil membangun paket Debian: $OutDeb"
Write-Host "SHA256: $hash"
