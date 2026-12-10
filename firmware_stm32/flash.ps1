param(
    [switch]$BuildOnly,
    [string]$SerialPort = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$BuildDir = Join-Path $Root "build"

# Configure & Build with Ninja + arm-none-eabi-gcc
cmake -S $Root -B $BuildDir -G Ninja
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

cmake --build $BuildDir
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

if ($BuildOnly) {
    Write-Host "Build succeeded: $BuildDir\rk3576_telemetry.elf" -ForegroundColor Green
    exit 0
}

if ($SerialPort -ne "") {
    $BinPath = Join-Path $BuildDir "rk3576_telemetry.bin"
    Write-Host "Flashing $BinPath over USB-TTL ($SerialPort)..." -ForegroundColor Cyan
    python (Join-Path $Root "uart_flash.py") $SerialPort $BinPath
    exit $LASTEXITCODE
}

# Flash via OpenOCD + ST-Link V2
$OpenOcd = "D:\MYSOFTWAREOFtechnology\openocd-v0.12.0-i686-w64-mingw32\bin\openocd.exe"
if (-not (Test-Path $OpenOcd)) {
    $cmd = Get-Command openocd -ErrorAction SilentlyContinue
    if ($cmd) { $OpenOcd = $cmd.Source }
    else { throw "openocd not found; install OpenOCD or update path in flash.ps1" }
}

$ElfPath = (Join-Path $BuildDir "rk3576_telemetry.elf") -replace "\\", "/"
Write-Host "Flashing $ElfPath via ST-Link..." -ForegroundColor Cyan
& $OpenOcd -f interface/stlink.cfg -f target/stm32f4x.cfg -c "program $ElfPath verify reset exit"
exit $LASTEXITCODE
