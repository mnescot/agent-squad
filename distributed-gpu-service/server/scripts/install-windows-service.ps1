<#
.SYNOPSIS
    Installs the GPU server as a Windows service using NSSM.

.DESCRIPTION
    NSSM (the Non-Sucking Service Manager, https://nssm.cc/) is a free, open
    source wrapper that turns any executable into a Windows service. This
    script downloads NSSM if needed, then registers the gpu-server entry
    point as a service that starts at boot.

    Run from an elevated PowerShell prompt.

.PARAMETER ServiceName
    Name to register the service under. Default: GPUServer.

.PARAMETER InstallDir
    Where to put NSSM. Default: C:\Program Files\nssm.

.PARAMETER VenvPath
    Path to the venv that contains gpu-server.exe (created by ``pip install -e .``).
#>

param(
    [string]$ServiceName = "GPUServer",
    [string]$InstallDir = "C:\Program Files\nssm",
    [Parameter(Mandatory = $true)][string]$VenvPath,
    [Parameter(Mandatory = $true)][string]$WorkingDir
)

$ErrorActionPreference = "Stop"

if (-not ([Security.Principal.WindowsPrincipal] `
        [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Run this script from an elevated (Administrator) PowerShell."
}

$nssmExe = Join-Path $InstallDir "nssm.exe"
if (-not (Test-Path $nssmExe)) {
    Write-Host "Downloading NSSM..."
    $tmp = Join-Path $env:TEMP "nssm.zip"
    Invoke-WebRequest -Uri "https://nssm.cc/release/nssm-2.24.zip" -OutFile $tmp
    Expand-Archive -Path $tmp -DestinationPath $env:TEMP -Force
    New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
    Copy-Item -Force "$env:TEMP\nssm-2.24\win64\nssm.exe" $nssmExe
}

$gpuServer = Join-Path $VenvPath "Scripts\gpu-server.exe"
if (-not (Test-Path $gpuServer)) {
    throw "gpu-server.exe not found at $gpuServer. Run 'pip install -e .[gpu]' in the venv first."
}

& $nssmExe install $ServiceName $gpuServer
& $nssmExe set $ServiceName AppDirectory $WorkingDir
& $nssmExe set $ServiceName Start SERVICE_AUTO_START
& $nssmExe set $ServiceName AppStdout (Join-Path $WorkingDir "gpu-server.out.log")
& $nssmExe set $ServiceName AppStderr (Join-Path $WorkingDir "gpu-server.err.log")
& $nssmExe set $ServiceName AppRotateFiles 1
& $nssmExe set $ServiceName AppRotateBytes 10485760

Write-Host ""
Write-Host "Service '$ServiceName' installed."
Write-Host "Start with:  Start-Service $ServiceName"
Write-Host "Logs:        $WorkingDir\gpu-server.{out,err}.log"
