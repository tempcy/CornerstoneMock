# Build Cornerstone Agent and optional Inno Setup installer.
# The installer version is written into the source tree first, so
# pyproject.toml, __version__, the setup filename, and ProductVersion match.
#
#   .\build-release.ps1                  # package the version already in pyproject.toml
#   .\build-release.ps1 -Version 0.4.1   # write 0.4.1 into source, then package that
#   .\build-release.ps1 -SyncOnly        # only update the source version files
param(
    [string]$Version = "",
    [switch]$SkipInstaller,
    [switch]$SyncOnly
)

$ErrorActionPreference = "Stop"
$Utf8 = [System.Text.UTF8Encoding]::new($false)
$Root = Split-Path -Parent $PSScriptRoot
$InstallerDir = $PSScriptRoot
$InitPath = Join-Path $Root "CornerstoneAgent\src\cornerstone_agent\__init__.py"
$ProjectPath = Join-Path $Root "CornerstoneAgent\pyproject.toml"

function Read-Utf8([string]$Path) {
    return [System.IO.File]::ReadAllText($Path)
}

function Write-Utf8([string]$Path, [string]$Text) {
    [System.IO.File]::WriteAllText($Path, $Text, $Utf8)
}

function Get-PyprojectVersion {
    $text = Read-Utf8 $ProjectPath
    $m = [regex]::Match($text, '(?m)^version\s*=\s*"(\d+\.\d+\.\d+)"')
    if (-not $m.Success) {
        throw "Could not read version from $ProjectPath"
    }
    return $m.Groups[1].Value
}

function Set-AgentSourceVersion([string]$NewVersion) {
    if ($NewVersion -notmatch '^\d+\.\d+\.\d+$') {
        throw "Agent version must be MAJOR.MINOR.PATCH (got '$NewVersion')."
    }

    $initText = Read-Utf8 $InitPath
    $initPattern = '__version__\s*=\s*"[^"]+"'
    if (-not [regex]::IsMatch($initText, $initPattern)) {
        throw "Could not find __version__ in $InitPath"
    }
    $initNew = [regex]::Replace(
        $initText,
        $initPattern,
        ('__version__ = "{0}"' -f $NewVersion),
        1
    )
    Write-Utf8 $InitPath $initNew

    $projectText = Read-Utf8 $ProjectPath
    $projectPattern = '(?m)^version\s*=\s*"[^"]+"'
    if (-not [regex]::IsMatch($projectText, $projectPattern)) {
        throw "Could not find version in $ProjectPath"
    }
    $projectNew = [regex]::Replace(
        $projectText,
        $projectPattern,
        ('version = "{0}"' -f $NewVersion),
        1
    )
    Write-Utf8 $ProjectPath $projectNew

    $writtenInit = Get-PyprojectVersion
    $initCheck = Read-Utf8 $InitPath
    if ($writtenInit -ne $NewVersion -or $initCheck -notmatch [regex]::Escape(('__version__ = "{0}"' -f $NewVersion))) {
        throw "Version sync failed: pyproject=$writtenInit expected=$NewVersion"
    }
    Write-Host "[agent-build] source version set to $NewVersion"
    return $NewVersion
}

if (-not $Version) {
    $Version = Get-PyprojectVersion
}
$Version = Set-AgentSourceVersion $Version
if ($SyncOnly) {
    Write-Host "[agent-build] SyncOnly: source is $Version. Installer was not built."
    exit 0
}

function Resolve-BuildPython {
    try {
        $exe = (& py -3.14 -c "import sys; print(sys.executable)" 2>$null | Out-String).Trim()
        if ($exe -and (Test-Path -LiteralPath $exe)) { return $exe }
    } catch { }
    $cmd = Get-Command python3 -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    throw "Python 3.11+ required to package Cornerstone Agent."
}

function Get-BuildId([string]$RepoRoot) {
    $ts = (Get-Date).ToUniversalTime().ToString("yyyyMMddHHmmss")
    $hash = $null
    Push-Location $RepoRoot
    try {
        $hash = (git rev-parse --short=7 HEAD 2>$null | Out-String).Trim()
    } finally {
        Pop-Location
    }
    if ($hash) { return "${ts}-${hash}" }
    return $ts
}

$BuildId = Get-BuildId $Root
$Staging = Join-Path $InstallerDir "staging"
$Dist = Join-Path $InstallerDir "dist"
$pyDist = Join-Path $InstallerDir "pydist"
$pyWork = Join-Path $InstallerDir "pywork"
New-Item -ItemType Directory -Force -Path $Staging, $Dist, $pyDist, $pyWork | Out-Null

Write-Host "[agent-build] Version $Version, build id $BuildId"
$hostPython = Resolve-BuildPython
$venv = Join-Path $InstallerDir ".venv-build"
$py = Join-Path $venv "Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Host "[agent-build] Create venv ..."
    & $hostPython -m venv $venv
    if (-not (Test-Path $py)) { throw "venv creation failed: $py" }
}
& $py -m pip install -U pip wheel setuptools pyinstaller "PySide6-Essentials==6.12.1"
if ($LASTEXITCODE -ne 0) { throw "pip install pyinstaller/PySide6 failed (exit $LASTEXITCODE)" }
& $py -m pip install --force-reinstall --no-build-isolation --no-deps -e (Join-Path $Root "CornerstoneAgent")
if ($LASTEXITCODE -ne 0) { throw "pip install -e CornerstoneAgent failed (exit $LASTEXITCODE)" }
$imported = (& $py -c "import cornerstone_agent; print(cornerstone_agent.__version__)" | Out-String).Trim()
if ($imported -ne $Version) {
    throw "Imported cornerstone_agent.__version__ '$imported' != '$Version'"
}

if (Test-Path $pyDist) { Remove-Item $pyDist -Recurse -Force }
if (Test-Path $pyWork) { Remove-Item $pyWork -Recurse -Force }
New-Item -ItemType Directory -Force -Path $pyDist, $pyWork | Out-Null
$spec = Join-Path $InstallerDir "specs\agent.spec"
Write-Host "[agent-build] PyInstaller ..."
& $py -m PyInstaller $spec --noconfirm --distpath $pyDist --workpath $pyWork
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed (exit $LASTEXITCODE)" }
$uiExe = Join-Path $pyDist "cornerstone-agent\cornerstone-agent-ui.exe"
$agentExe = Join-Path $pyDist "cornerstone-agent\cornerstone-agent.exe"
if (-not (Test-Path -LiteralPath $agentExe)) { throw "service exe missing: $agentExe" }
if (-not (Test-Path -LiteralPath $uiExe)) { throw "console exe missing: $uiExe" }

$agentOut = Join-Path $Staging "Agent"
if (Test-Path $agentOut) { Remove-Item $agentOut -Recurse -Force }
New-Item -ItemType Directory -Force -Path $agentOut | Out-Null
Copy-Item (Join-Path $pyDist "cornerstone-agent\*") $agentOut -Recurse -Force
$cfgDir = Join-Path $Staging "config"
New-Item -ItemType Directory -Force -Path $cfgDir | Out-Null
Copy-Item (Join-Path $Root "CornerstoneAgent\cornerstone-agent.config.example.json") `
    (Join-Path $cfgDir "cornerstone-agent.config.example.json") -Force
Copy-Item (Join-Path $Root "CornerstoneAgent\rules") (Join-Path $agentOut "rules") -Recurse -Force
# 控制台标题读安装目录下的 build-info.json。不写这份文件时，旧版残留会让窗口一直显示旧版本。
$buildInfo = [ordered]@{
    product  = "CornerstoneAgent"
    version  = $Version
    build_id = $BuildId
    built_at = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ssK")
}
$buildInfoJson = ($buildInfo | ConvertTo-Json -Compress) + "`n"
[IO.File]::WriteAllText(
    (Join-Path $agentOut "build-info.json"),
    $buildInfoJson,
    [Text.UTF8Encoding]::new($false)
)

if ($SkipInstaller) {
    Write-Host "[agent-build] SkipInstaller. Staging: $agentOut"
    exit 0
}

$iscc = @(
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles}\Inno Setup 6\ISCC.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) {
    Write-Warning "[agent-build] Inno Setup 6 (ISCC.exe) not found. Staging is ready: $Staging"
    exit 0
}

$stagingIss = (Resolve-Path -LiteralPath $Staging).Path.Replace("\", "/")
$distIss = (Resolve-Path -LiteralPath $Dist).Path.Replace("\", "/")
Write-Host "[agent-build] Compile installer ..."
& $iscc (Join-Path $InstallerDir "CornerstoneAgent.iss") "/DStagingRoot=$stagingIss" "/DOutputDir=$distIss" "/DMyAppVersion=$Version" "/DMyBuildId=$BuildId"
if ($LASTEXITCODE -ne 0) { throw "ISCC failed (exit $LASTEXITCODE)" }
$setupExe = Join-Path $Dist "CornerstoneAgent-Setup-$Version-$BuildId.exe"
if (-not (Test-Path -LiteralPath $setupExe)) {
    throw "Installer was not written: $setupExe"
}
Write-Host "[agent-build] Done: $setupExe"
