# Register or remove the Cornerstone Agent Windows service (NSSM, LocalSystem, auto-start).
# Called by the installer. Does not delete %APPDATA%\CornerstoneAgent.
param(
    [Parameter(Mandatory = $true)]
    [string]$AppDir,
    [ValidateSet("apply", "remove")]
    [string]$Action = "apply",
    [switch]$Create
)

$ErrorActionPreference = "Stop"
$ServiceName = "CornerstoneAgent"

function Test-IsAdministrator {
    $principal = New-Object Security.Principal.WindowsPrincipal(
        [Security.Principal.WindowsIdentity]::GetCurrent())
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Write-SvcLog {
    param([string]$Message, [string]$LogPath)
    if (-not $LogPath) { return }
    $dir = Split-Path -Parent $LogPath
    if ($dir) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    $line = "{0} {1}" -f (Get-Date -Format "o"), $Message
    Add-Content -Path $LogPath -Value $line -Encoding UTF8
}

function Invoke-Nssm {
    param(
        [string]$Nssm,
        [string]$LogPath,
        [Parameter(ValueFromRemainingArguments = $true)][string[]]$NssmArgs
    )
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $output = & $Nssm @NssmArgs 2>&1 | ForEach-Object { "$_" }
    } finally {
        $ErrorActionPreference = $prev
    }
    $code = $LASTEXITCODE
    $detail = if ($output) { ($output -join " | ") } else { "" }
    Write-SvcLog "nssm $($NssmArgs -join ' ') -> exit=$code $detail" $LogPath
    if ($code -ne 0) {
        throw "NSSM failed (exit $code): $($NssmArgs -join ' ') $detail"
    }
    return $detail
}

function Get-NssmValue {
    param([string]$Nssm, [string]$Key)
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $output = & $Nssm get $ServiceName $Key 2>&1 | ForEach-Object { "$_" }
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prev
    }
    if ($code -ne 0) { return "" }
    return (($output | Where-Object { $_ -ne $null }) -join "`n").Trim()
}

function Get-ConfigFromParameters {
    param([string]$Parameters)
    if ($Parameters -match '(?i)--config\s+"([^"]+)"') { return $Matches[1] }
    if ($Parameters -match '(?i)--config\s+(\S+)') { return $Matches[1] }
    return ""
}

function Stop-AgentProcesses {
    foreach ($name in @("cornerstone-agent", "cornerstone-agent-ui")) {
        Get-Process -Name $name -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    }
}

if (-not (Test-IsAdministrator)) {
    Write-Error "Administrator required to manage the $ServiceName service."
    exit 1
}

$nssm = Join-Path $AppDir "tools\nssm.exe"
$exe = Join-Path $AppDir "cornerstone-agent.exe"
$defaultConfig = Join-Path $env:APPDATA "CornerstoneAgent\cornerstone-agent.config.json"
$logPath = Join-Path $env:APPDATA "CornerstoneAgent\logs\install-service.log"

$existing = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($existing -and $nssm -and (Test-Path -LiteralPath $nssm)) {
    $kept = Get-ConfigFromParameters (Get-NssmValue -Nssm $nssm -Key "AppParameters")
    if ($kept) {
        $logPath = Join-Path (Split-Path -Parent $kept) "logs\install-service.log"
    }
}

Write-SvcLog "action=$Action create=$Create app=$AppDir" $logPath

if ($Action -eq "remove") {
    if ($existing) {
        if ($existing.Status -ne "Stopped") {
            Stop-Service -Name $ServiceName -Force -ErrorAction SilentlyContinue
            Start-Sleep -Seconds 2
        }
        & sc.exe delete $ServiceName | Out-Null
        Write-SvcLog "sc delete $ServiceName -> $LASTEXITCODE" $logPath
        $deadline = (Get-Date).AddSeconds(8)
        while ((Get-Date) -lt $deadline) {
            if (-not (Get-Service -Name $ServiceName -ErrorAction SilentlyContinue)) { break }
            Start-Sleep -Milliseconds 300
        }
    }
    Stop-AgentProcesses
    Write-SvcLog "removed" $logPath
    exit 0
}

if (-not $existing -and -not $Create) {
    Write-SvcLog "no service and -Create not set; nothing to do" $logPath
    exit 0
}

if (-not (Test-Path -LiteralPath $nssm)) { throw "NSSM not found: $nssm" }
if (-not (Test-Path -LiteralPath $exe)) { throw "Agent executable not found: $exe" }

if ($existing -and $existing.Status -ne "Stopped") {
    Stop-Service -Name $ServiceName -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
}
Stop-AgentProcesses

$created = $false
if (-not (Get-Service -Name $ServiceName -ErrorAction SilentlyContinue)) {
    Invoke-Nssm $nssm $logPath install $ServiceName $exe
    $created = $true
    Start-Sleep -Milliseconds 400
}

$parameters = ""
if (-not $created) { $parameters = Get-NssmValue -Nssm $nssm -Key "AppParameters" }
$configPath = Get-ConfigFromParameters $parameters
if (-not $configPath) { $configPath = $defaultConfig }
$configDir = Split-Path -Parent $configPath
New-Item -ItemType Directory -Force -Path $configDir | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $configDir "logs") | Out-Null
$logPath = Join-Path $configDir "logs\install-service.log"

$appParameters = '--config "{0}" run' -f $configPath
Invoke-Nssm $nssm $logPath set $ServiceName Application $exe
Invoke-Nssm $nssm $logPath set $ServiceName AppDirectory $AppDir
Invoke-Nssm $nssm $logPath set $ServiceName AppParameters $appParameters
Invoke-Nssm $nssm $logPath set $ServiceName DisplayName "Cornerstone Agent"
Invoke-Nssm $nssm $logPath set $ServiceName Description "Cornerstone edge agent: orchestrator HTTP, timeseries, rules, heartbeat"
Invoke-Nssm $nssm $logPath set $ServiceName Start SERVICE_AUTO_START
Invoke-Nssm $nssm $logPath set $ServiceName AppExit Default Restart
Invoke-Nssm $nssm $logPath set $ServiceName AppEnvironmentExtra "PYTHONUTF8=1`nPYTHONIOENCODING=utf-8`nCORNERSTONE_SERVICE_MODE=1"

if ($created) {
    Invoke-Nssm $nssm $logPath set $ServiceName ObjectName LocalSystem
    Invoke-Nssm $nssm $logPath set $ServiceName AppStdout (Join-Path $configDir "logs\agent-stdout.log")
    Invoke-Nssm $nssm $logPath set $ServiceName AppStderr (Join-Path $configDir "logs\agent-stderr.log")
    Invoke-Nssm $nssm $logPath set $ServiceName AppRotateFiles 1
    Invoke-Nssm $nssm $logPath set $ServiceName AppRotateBytes 1048576
}

# 安装时一并配置控制台重启权限：默认 ACL 只让交互用户查询，不能 START/STOP。
# 给 IU 补上 RP/WP（及暂停），登录用户开控制台即可启停，不必每次 UAC。
$serviceSddl = "D:(A;;CCLCSWRPWPDTLOCRRC;;;SY)(A;;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;BA)(A;;CCLCSWRPWPDTLOCRRC;;;IU)(A;;CCLCSWLOCRRC;;;SU)S:(AU;FA;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;WD)"
$prev = $ErrorActionPreference
$ErrorActionPreference = "Continue"
$sdOut = & sc.exe sdset $ServiceName $serviceSddl 2>&1 | ForEach-Object { "$_" }
$sdExit = $LASTEXITCODE
$ErrorActionPreference = $prev
Write-SvcLog "sc sdset interactive start/stop -> exit=$sdExit $($sdOut -join ' | ')" $logPath
if ($sdExit -ne 0) {
    throw "安装时配置服务启停权限失败（sc sdset exit=$sdExit）。控制台将无法重启服务。"
}

try {
    Start-Service -Name $ServiceName -ErrorAction Stop
    Write-SvcLog "started $ServiceName config=$configPath" $logPath
} catch {
    Write-SvcLog "Start-Service warning: $($_.Exception.Message)" $logPath
}

exit 0
