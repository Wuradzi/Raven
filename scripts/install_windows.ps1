# Raven installer for Windows (PowerShell 5.1+). See docs/WINDOWS_SETUP.md.
#
# Safe by design: it never prints or stores API keys, never overwrites an existing config.json
# or .env, never changes system settings and installs no system software. The Ukrainian SAPI
# voice and the speech models stay explicit manual steps (docs/WINDOWS_SETUP.md).
#
# Usage: powershell -ExecutionPolicy Bypass -File scripts\install_windows.ps1 [-Profile desktop|edge] [-CheckOnly]
# Python override: $env:RAVEN_PYTHON = "C:\Python312\python.exe"
param(
    [ValidateSet('desktop', 'edge')][string]$Profile = 'desktop',
    [switch]$CheckOnly
)
$ErrorActionPreference = 'Stop'

function Say($text) { Write-Output $text }
function Fail($text) { Write-Error "ПОМИЛКА: $text"; exit 1 }

$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $Root
Say "Raven: установка на Windows, профіль $Profile, тека $Root"

# --- 1. Python >= 3.10 (3.12 recommended) ------------------------------------
function Find-Python {
    $candidates = @()
    if ($env:RAVEN_PYTHON) { $candidates += , @($env:RAVEN_PYTHON) }
    $candidates += , @('py', '-3.12')
    $candidates += , @('python')
    foreach ($candidate in $candidates) {
        $exe = $candidate[0]
        $extra = @()
        if ($candidate.Length -gt 1) { $extra = $candidate[1..($candidate.Length - 1)] }
        if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
        & $exe @extra -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" 2>$null
        if ($LASTEXITCODE -eq 0) { return , (@($exe) + $extra) }
    }
    return $null
}
$Python = Find-Python
if (-not $Python) { Fail "Потрібен Python 3.10+ (рекомендовано 3.12): https://www.python.org/downloads/" }
$PyExe = $Python[0]
$PyArgs = @()
if ($Python.Length -gt 1) { $PyArgs = $Python[1..($Python.Length - 1)] }
Say ("Python: " + (& $PyExe @PyArgs --version 2>&1))

$VenvPython = Join-Path $Root '.venv\Scripts\python.exe'

# --- 2. Virtual environment and dependencies --------------------------------
if (-not $CheckOnly) {
    if (-not (Test-Path $VenvPython)) {
        Say "Створюю .venv"
        & $PyExe @PyArgs -m venv .venv
        if ($LASTEXITCODE -ne 0) { Fail "Не вдалося створити .venv" }
    } else {
        Say ".venv уже є — використовую його."
    }
    & $VenvPython install.py --profile $Profile
    if ($LASTEXITCODE -ne 0) { Fail "install.py завершився з помилкою" }

    # --- 3. Local config and .env (never overwritten) -----------------------
    if (Test-Path config.json) {
        Say "config.json уже є — не змінюю."
    } else {
        Copy-Item config.example.json config.json
        Say "Створено config.json із config.example.json."
    }
    if (Test-Path .env) {
        Say ".env уже є — не змінюю."
    } elseif (Test-Path .env.example) {
        Copy-Item .env.example .env
        Say "Створено порожній .env із шаблону. Додайте ключі самі (GROQ_API_KEY, GEMINI_API_KEY);"
        Say "скрипт ключів не запитує й не зберігає."
    }
    foreach ($dir in 'data', 'cache', 'logs', 'models') { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
} else {
    Say "-CheckOnly: лише перевірка середовища."
}

# --- 4. Readiness check (read-only) -------------------------------------------
if (Test-Path $VenvPython) {
    & $VenvPython install.py --check --profile $Profile
} else {
    & $PyExe @PyArgs install.py --check --profile $Profile
}
if ($LASTEXITCODE -ne 0) { Say "Перевірка виявила зауваження (див. вище)." }

Say @"

Далі (див. docs/WINDOWS_SETUP.md):
  1. Установіть український SAPI-голос (Volodymyr) для озвучення.
  2. Ключі API — лише у .env, не в командному рядку.
  3. Моделі завантажуйте явно: .\.venv\Scripts\python.exe tools\download_vosk_model.py
  4. Майстер: .\.venv\Scripts\python.exe main.py --setup
  5. Запуск: .\.venv\Scripts\python.exe main.py
"@
