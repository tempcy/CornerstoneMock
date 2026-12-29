# 为 Cornerstone Bridge TCP 网关放行入站 TCP，或在卸载时删除该规则。
param(
    [Parameter(Mandatory = $true)]
    [string]$AppDir,
    [Parameter(Mandatory = $true)]
    [string]$ConfigDir,
    [ValidateSet("open", "remove")]
    [string]$Action = "open"
)

$ErrorActionPreference = "Stop"
$RuleName = "Cornerstone Bridge TCP"

. (Join-Path $PSScriptRoot "merge-config.ps1")

function Write-FirewallLog {
    param([string]$Message)
    Write-Host $Message
    if (-not $ConfigDir) { return }
    $logDir = Join-Path $ConfigDir "logs"
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    $line = "{0} {1}" -f (Get-Date -Format "o"), $Message
    Add-Content -Path (Join-Path $logDir "post-install.log") -Value $line -Encoding UTF8
}

function Test-IsAdministrator {
    $principal = New-Object Security.Principal.WindowsPrincipal(
        [Security.Principal.WindowsIdentity]::GetCurrent())
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-BridgeListenPort {
    $toml = Join-Path $ConfigDir "cornerstone-bridge.config.toml"
    $json = Join-Path $ConfigDir "cornerstone-bridge.config.json"
    $data = $null
    if (Test-Path -LiteralPath $toml) {
        $data = Read-FlatTomlHashtable $toml
    } elseif (Test-Path -LiteralPath $json) {
        $data = Read-JsonConfigFile $json
    }
    $port = 54321
    if ($null -ne $data -and $null -ne $data.port -and "$($data.port)" -ne "") {
        $port = [int]$data.port
    }
    if ($port -lt 1 -or $port -gt 65535) {
        throw "Bridge TCP 端口无效: $port"
    }
    return $port
}

function Invoke-Netsh {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$NetshArgs)
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $output = & netsh @NetshArgs 2>&1 | ForEach-Object { "$_" }
    } finally {
        $ErrorActionPreference = $prev
    }
    $text = if ($output) { ($output -join "`n") } else { "" }
    return @{ Code = $LASTEXITCODE; Text = $text }
}

if ($Action -eq "remove") {
    $removed = Invoke-Netsh advfirewall firewall delete rule "name=$RuleName"
    Write-FirewallLog "删除防火墙规则「$RuleName」 exit=$($removed.Code)"
    exit 0
}

if (-not (Test-IsAdministrator)) {
    throw "放行 Bridge TCP 防火墙需要管理员权限"
}

$exe = Join-Path $AppDir "Bridge\cornerstone-bridge.exe"
if (-not (Test-Path -LiteralPath $exe)) {
    throw "未找到 Bridge 程序: $exe"
}

$port = Get-BridgeListenPort
Write-FirewallLog "放行 Bridge TCP 入站 $port 程序 $exe"

# 同名规则只保留一条，端口以当前配置为准。
Invoke-Netsh advfirewall firewall delete rule "name=$RuleName" | Out-Null
$added = Invoke-Netsh advfirewall firewall add rule "name=$RuleName" dir=in action=allow protocol=TCP "localport=$port" "program=`"$exe`"" profile=any enable=yes
if ($added.Code -ne 0) {
    $detail = (($added.Text -replace "\s+", " ").Trim())
    if (-not $detail) { $detail = "netsh 失败" }
    throw "放行 Bridge TCP 防火墙失败：$detail"
}

$shown = Invoke-Netsh advfirewall firewall show rule "name=$RuleName"
if ($shown.Code -ne 0 -or $shown.Text -notmatch [regex]::Escape($RuleName)) {
    throw "防火墙规则未生效：$RuleName"
}
Write-FirewallLog "已放行入站 TCP $port（$RuleName）"
exit 0