<#
.SYNOPSIS
    One-click installer & upgrader for 论文伴读台 (Paper Companion) Antigravity plugin on Windows.

.DESCRIPTION
    Clones/copies the plugin runtime into Antigravity's user plugin directory
    (%USERPROFILE%\.gemini\config\plugins\paper-companion), sets up an isolated
    Python virtual environment with required dependencies (PyMuPDF, Pillow),
    generates mcp_config.json, and runs --doctor self-check.
    Re-running this script after `git pull` upgrades the plugin while preserving
    your existing library path and data/ (reading history, guides, crops).

.EXAMPLE
    .\install.ps1
    .\install.ps1 -LibraryRoot "E:\MyPapers" -Author "Alex"
    .\install.ps1 -NonInteractive -UseSystemPython
#>
[CmdletBinding()]
param(
    [string]$LibraryRoot = "",
    [string]$PluginDir = "",
    [string]$Author = "",
    [switch]$UseSystemPython,
    [switch]$SkipDeps,
    [switch]$NonInteractive
)

$ErrorActionPreference = "Stop"

function Write-Step([string]$Msg) {
    Write-Host "[Paper Companion] $Msg" -ForegroundColor Cyan
}

function Write-Ok([string]$Msg) {
    Write-Host "[OK] $Msg" -ForegroundColor Green
}

function Write-Warn([string]$Msg) {
    Write-Host "[WARN] $Msg" -ForegroundColor Yellow
}

function Find-Python310 {
    $candidates = @(
        @{ Exe = "python"; Prefix = @() },
        @{ Exe = "py"; Prefix = @("-3") },
        @{ Exe = "python3"; Prefix = @() }
    )
    foreach ($cand in $candidates) {
        $cmd = Get-Command $cand.Exe -ErrorAction SilentlyContinue
        if (-not $cmd) { continue }
        try {
            $args = @() + $cand.Prefix + @("-c", "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}|{sys.executable}')")
            $out = & $cmd.Source @args 2>$null
            if ($LASTEXITCODE -eq 0 -and $out) {
                $line = ($out | Select-Object -First 1).ToString().Trim()
                $parts = $line -split "\|", 2
                if ($parts.Count -eq 2) {
                    $ver = [version]$parts[0]
                    if ($ver -ge [version]"3.10") {
                        return $parts[1]
                    }
                }
            }
        } catch {
            continue
        }
    }
    return $null
}

$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $PluginDir) {
    $PluginDir = Join-Path $env:USERPROFILE ".gemini\config\plugins\paper-companion"
}
$PluginDir = [System.IO.Path]::GetFullPath($PluginDir)
$ExistingConfigPath = Join-Path $PluginDir "mcp_config.json"

# Preserve existing user configuration on upgrade
$ExistingLibRoot = ""
$ExistingAuthor = ""
if (Test-Path -LiteralPath $ExistingConfigPath) {
    try {
        $cfg = Get-Content -LiteralPath $ExistingConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($cfg.mcpServers -and $cfg.mcpServers.reader -and $cfg.mcpServers.reader.env) {
            if ($cfg.mcpServers.reader.env.PAPER_LIBRARY_ROOT) {
                $ExistingLibRoot = [string]$cfg.mcpServers.reader.env.PAPER_LIBRARY_ROOT
            }
            if ($cfg.mcpServers.reader.env.PAPER_COMPANION_AUTHOR) {
                $ExistingAuthor = [string]$cfg.mcpServers.reader.env.PAPER_COMPANION_AUTHOR
            }
        }
    } catch {
        Write-Warn "Unable to read existing mcp_config.json; a fresh config will be generated."
    }
}

Write-Step "Detecting Python 3.10+..."
$BasePython = Find-Python310
if (-not $BasePython) {
    Write-Error "Python 3.10 or newer was not found in PATH. Please install Python 3.10+ from https://www.python.org/downloads/ and re-run."
    exit 1
}
Write-Ok "Found Python: $BasePython"

# Resolve library root
if (-not $LibraryRoot) {
    if ($ExistingLibRoot) {
        $LibraryRoot = $ExistingLibRoot
        Write-Step "Upgrade detected — preserving existing library path: $LibraryRoot"
    } else {
        $DefaultLib = Join-Path ([Environment]::GetFolderPath("MyDocuments")) "PaperCompanionLibrary"
        if ($NonInteractive) {
            $LibraryRoot = $DefaultLib
        } else {
            Write-Host ""
            Write-Host "请输入你的本地 PDF 文献库目录（直接回车使用默认路径）:" -ForegroundColor White
            Write-Host "  默认: $DefaultLib" -ForegroundColor DarkGray
            $inputPath = Read-Host "文献库路径"
            if ([string]::IsNullOrWhiteSpace($inputPath)) {
                $LibraryRoot = $DefaultLib
            } else {
                $LibraryRoot = $inputPath.Trim().Trim('"')
            }
        }
    }
}
$LibraryRoot = [System.IO.Path]::GetFullPath($LibraryRoot)
if (-not (Test-Path -LiteralPath $LibraryRoot)) {
    New-Item -ItemType Directory -Path $LibraryRoot -Force | Out-Null
    Write-Ok "Created PDF library directory: $LibraryRoot"
}

if (-not $Author) {
    if ($ExistingAuthor) {
        $Author = $ExistingAuthor
    } else {
        $Author = "Reader"
    }
}

# Copy plugin bundle (preserving data/ across upgrades)
Write-Step "Installing plugin files to $PluginDir ..."
New-Item -ItemType Directory -Path $PluginDir, (Join-Path $PluginDir "assets"), (Join-Path $PluginDir "paper_core"), (Join-Path $PluginDir "ui"), (Join-Path $PluginDir "data") -Force | Out-Null

Copy-Item -LiteralPath (Join-Path $RepoRoot "plugin.json") -Destination (Join-Path $PluginDir "plugin.json") -Force
Copy-Item -LiteralPath (Join-Path $RepoRoot "README.md") -Destination (Join-Path $PluginDir "README.md") -Force
Copy-Item -LiteralPath (Join-Path $RepoRoot "requirements.txt") -Destination (Join-Path $PluginDir "requirements.txt") -Force
Copy-Item -LiteralPath (Join-Path $RepoRoot "run_server.py") -Destination (Join-Path $PluginDir "run_server.py") -Force
Copy-Item -LiteralPath (Join-Path $RepoRoot "assets\logo.svg") -Destination (Join-Path $PluginDir "assets\logo.svg") -Force
Copy-Item -LiteralPath (Join-Path $RepoRoot "ui\reader.html") -Destination (Join-Path $PluginDir "ui\reader.html") -Force

Get-ChildItem -LiteralPath (Join-Path $RepoRoot "paper_core") -Filter "*.py" -File | ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $PluginDir "paper_core\$($_.Name)") -Force
}

# Set up Python environment
$RuntimePython = $BasePython
if (-not $UseSystemPython) {
    $VenvDir = Join-Path $PluginDir ".venv"
    $VenvPython = Join-Path $VenvDir "Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $VenvPython)) {
        Write-Step "Creating isolated Python virtual environment in $VenvDir ..."
        & $BasePython -m venv $VenvDir
        if ($LASTEXITCODE -ne 0) {
            throw "Failed to create virtual environment at $VenvDir"
        }
    }
    $RuntimePython = $VenvPython
}

if (-not $SkipDeps) {
    Write-Step "Installing Python dependencies (pymupdf, Pillow)..."
    & $RuntimePython -m pip install --disable-pip-version-check -r (Join-Path $PluginDir "requirements.txt")
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to install Python dependencies from requirements.txt"
    }
    Write-Ok "Dependencies installed."
}

# Generate or merge mcp_config.json (UTF-8 without BOM, atomic write + backup on upgrade)
$DataDir = Join-Path $PluginDir "data"
$ServerScript = Join-Path $PluginDir "run_server.py"
if (Test-Path -LiteralPath $ExistingConfigPath) {
    Copy-Item -LiteralPath $ExistingConfigPath -Destination "$ExistingConfigPath.bak" -Force
}

$mergePy = @'
import json, os, sys, tempfile
from pathlib import Path

cfg_path = Path(sys.argv[1])
py_exe, server_py, lib_root, data_dir, author = sys.argv[2:7]

cfg = {}
if cfg_path.is_file():
    try:
        loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            cfg = loaded
    except Exception:
        cfg = {}

servers = cfg.get("mcpServers")
if not isinstance(servers, dict):
    servers = {}
reader = servers.get("reader")
if not isinstance(reader, dict):
    reader = {}
env_map = reader.get("env")
if not isinstance(env_map, dict):
    env_map = {}

env_map["PAPER_LIBRARY_ROOT"] = lib_root
if not env_map.get("PAPER_COMPANION_DATA_DIR"):
    env_map["PAPER_COMPANION_DATA_DIR"] = data_dir
env_map["PAPER_COMPANION_AUTHOR"] = author

reader["command"] = py_exe
reader["args"] = [server_py]
reader["env"] = env_map
servers["reader"] = reader
cfg["mcpServers"] = servers

fd, tmp_name = tempfile.mkstemp(dir=str(cfg_path.parent), prefix=".mcp_config_", suffix=".tmp")
tmp_path = Path(tmp_name)
try:
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp_path, cfg_path)
except Exception:
    tmp_path.unlink(missing_ok=True)
    raise
'@
$mergePy | & $BasePython - $ExistingConfigPath $RuntimePython $ServerScript $LibraryRoot $DataDir $Author
if ($LASTEXITCODE -ne 0) {
    throw "Failed to write $ExistingConfigPath"
}
Write-Ok "Wrote $ExistingConfigPath"

# Run --doctor verification
Write-Step "Running health check (--doctor)..."
$prevLib = $env:PAPER_LIBRARY_ROOT
$prevData = $env:PAPER_COMPANION_DATA_DIR
$prevAuth = $env:PAPER_COMPANION_AUTHOR
try {
    $env:PAPER_LIBRARY_ROOT = $LibraryRoot
    $env:PAPER_COMPANION_DATA_DIR = $DataDir
    $env:PAPER_COMPANION_AUTHOR = $Author
    $doctorOut = & $RuntimePython $ServerScript --doctor
    if ($LASTEXITCODE -ne 0) {
        throw "Health check failed with exit code $LASTEXITCODE"
    }
    Write-Host $doctorOut -ForegroundColor DarkGray
} finally {
    $env:PAPER_LIBRARY_ROOT = $prevLib
    $env:PAPER_COMPANION_DATA_DIR = $prevData
    $env:PAPER_COMPANION_AUTHOR = $prevAuth
}

Write-Host ""
Write-Ok "论文伴读台 (Paper Companion) 已成功安装到 Antigravity！"
Write-Host "  插件目录 : $PluginDir"
Write-Host "  文献目录 : $LibraryRoot"
Write-Host "  数据目录 : $DataDir"
Write-Host ""
Write-Host "下一步：" -ForegroundColor White
Write-Host "  1. 将你的 PDF 论文放入文献目录，或打开伴读台后点击顶部「导入PDF」。"
Write-Host "  2. 在 Antigravity 中打开 Customizations / Plugins，确认启用「论文伴读台」(若未立即显示请刷新或重启 Antigravity)。"
Write-Host "  3. 日后升级只需在仓库目录执行 git pull 后重新运行本脚本，你的文献与阅读进度会自动保留。"
