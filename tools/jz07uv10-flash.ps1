$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

function Invoke-Fastboot {
    # Windows PowerShell captures fastboot's normal stderr as ErrorRecord objects.
    $ErrorActionPreference = 'Continue'
    $output = & .\fastboot.exe @args 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "fastboot $args failed: $($output -join ' ')"
    }
    $output | ForEach-Object { $_.ToString() }
}

function Get-FastbootValue($name) {
    $lines = Invoke-Fastboot -s $serial getvar $name
    $pattern = '^' + [regex]::Escape($name) + ':\s*(\S+)\s*$'
    foreach ($line in $lines) {
        if ($line -match $pattern) { return $Matches[1] }
    }
    throw "Fastboot did not report $name"
}

function Convert-FastbootSize($number) {
    if ($number -match '^0x[0-9a-f]+$') {
        return [Convert]::ToInt64($number.Substring(2), 16)
    }
    if ($number -match '^\d+$') { return [Int64]$number }
    throw "Invalid fastboot size: $number"
}

function Read-ImageHeader($path, $length) {
    $file = [IO.File]::OpenRead((Get-Item -LiteralPath $path).FullName)
    try {
        $bytes = New-Object byte[] $length
        if ($file.Read($bytes, 0, $length) -ne $length) { throw "Truncated $path" }
        return ,$bytes
    } finally { $file.Dispose() }
}

try {
    $boot = Read-ImageHeader boot.img 44
    $system = Read-ImageHeader system.img 28
    $secondSize = [BitConverter]::ToUInt32($boot, 24)
    if ([Text.Encoding]::ASCII.GetString($boot, 0, 8) -cne 'ANDROID!' -or
        [BitConverter]::ToUInt32($boot, 36) -ne 2048 -or
        [BitConverter]::ToUInt32($boot, 40) -ne 0 -or $secondSize -eq 0) {
        throw 'Expected U-Boot boot.img with Android v0 header and a second stage'
    }
    $blockSize = [BitConverter]::ToUInt32($system, 12)
    $blocks = [BitConverter]::ToUInt32($system, 16)
    if ([BitConverter]::ToUInt32($system, 0) -ne 0xed26ff3aL -or
        [UInt64]$blocks * $blockSize -ne 800MB) {
        throw 'Expected an 800 MiB sparse system.img'
    }
    $version = Invoke-Fastboot --version
    if (-not ($version -match '^fastboot version 32\.0\.0-')) {
        throw 'Use the bundled fastboot 32.0.0 (supports sparse splitting)'
    }
    $devices = @(Invoke-Fastboot devices | Where-Object { $_ -match '\s+fastboot\s*$' })
    if ($devices.Count -ne 1) { throw 'Connect exactly one device in U-Boot fastboot' }
    $serial = ($devices[0] -split '\s+')[0]
    if ((Get-FastbootValue product) -ne 'jz07uv10') { throw 'Expected JZ07U_V10 U-Boot' }
    if ((Convert-FastbootSize (Get-FastbootValue 'partition-size:boot')) -ne 16MB -or
        (Convert-FastbootSize (Get-FastbootValue 'partition-size:system')) -ne 800MB) {
        throw 'Unexpected boot/system partition sizes'
    }
    $limit = Convert-FastbootSize (Get-FastbootValue 'max-download-size')
    if ($limit -lt 1MB -or $limit -gt 32MB -or
        (Get-Item -LiteralPath boot.img).Length -gt [Math]::Min($limit, 16MB)) {
        throw 'Invalid download limit or boot.img too large'
    }
} catch {
    Write-Host "Preflight failed (no partition written): $_"
    exit 1
}

Write-Host "Device $serial; p22 boot and p23 system will be written."
if ((Read-Host 'Type FLASH to proceed') -cne 'FLASH') { exit 0 }
try {
    Invoke-Fastboot -s $serial flash boot boot.img
    Invoke-Fastboot -s $serial -S $limit flash system system.img
    Invoke-Fastboot -s $serial reboot
} catch {
    Write-Host "Flash or reboot failed; further commands were not run: $_"
    exit 1
}
