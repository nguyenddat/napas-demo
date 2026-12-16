param(
    [int]$Duration = 180,
    [int]$Concurrency = 24,
    [int]$Burst = 24
)

$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '../ec2-napas-app-server/.venv/Scripts/python.exe'
$keys = Join-Path $env:TEMP 'napas-bank-demo-ssh'
foreach ($path in @($python, "$keys/id_ed25519", "$keys/BANK_A.pem")) {
    if (-not (Test-Path -LiteralPath $path)) {
        throw "Thiếu tệp cần thiết: $path"
    }
}
Push-Location $PSScriptRoot
try {
    & $python test-load.py --ssh-key "$keys/id_ed25519" --bank-key "$keys/BANK_A.pem" --duration $Duration --concurrency $Concurrency --burst $Burst
    if ($LASTEXITCODE) {
        throw 'Có kiểm tra chưa đạt. Xem load-results trước khi chạy lại.'
    }
} finally {
    Pop-Location
}
