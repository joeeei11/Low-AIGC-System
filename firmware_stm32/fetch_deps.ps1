$ErrorActionPreference = "Stop"
$TpDir = Join-Path (Split-Path -Parent $MyInvocation.MyCommand.Path) "third_party"
New-Item -ItemType Directory -Force -Path $TpDir | Out-Null

if (-not (Test-Path (Join-Path $TpDir "tinyusb"))) {
    git clone --depth 1 --branch 0.17.0 https://github.com/hathach/tinyusb.git (Join-Path $TpDir "tinyusb")
}
if (-not (Test-Path (Join-Path $TpDir "cmsis_device_f4"))) {
    git clone --depth 1 https://github.com/STMicroelectronics/cmsis_device_f4.git (Join-Path $TpDir "cmsis_device_f4")
}
if (-not (Test-Path (Join-Path $TpDir "cmsis_core"))) {
    git clone --depth 1 https://github.com/ARM-software/CMSIS_5.git --filter=blob:none --sparse (Join-Path $TpDir "cmsis_core")
    git -C (Join-Path $TpDir "cmsis_core") sparse-checkout set CMSIS/Core/Include
}
Write-Host "STM32 third-party dependencies ready in $TpDir" -ForegroundColor Green
