# Set CORNERSTONE_UPDATE_TOKEN on CornerstoneBridge (NSSM AppEnvironmentExtra) and restart.
# Run as Administrator on the instrument PC.
param(
    [Parameter(Mandatory = $true)]
    [string]$Token,
    [string]$ServiceName = "CornerstoneBridge",
    [string]$AppDir = "C:\Program Files\CornerstoneMock"
)

$ErrorActionPreference = "Stop"
if (-not $Token.Trim()) { throw "Token is empty" }

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)
if (-not $isAdmin) {
    throw "请右键 PowerShell →「以管理员身份运行」后再执行本脚本。"
}

$nssm = Join-Path $AppDir "tools\nssm.exe"
if (-not (Test-Path -LiteralPath $nssm)) {
    throw "nssm not found: $nssm"
}

$svc = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if (-not $svc) {
    throw "Service not found: $ServiceName"
}

# Read existing AppEnvironmentExtra (nssm may print KEY=VALUE lines)
$existing = (& $nssm get $ServiceName AppEnvironmentExtra 2>$null | Out-String)
if ($existing -match 'Can''t open service|Error setting|failed') {
    $existing = ""
}

$vars = [ordered]@{}
foreach ($line in ($existing -split "`r?`n")) {
    $t = $line.Trim()
    if (-not $t) { continue }
    if ($t -notmatch '^[A-Za-z_][A-Za-z0-9_]*=') { continue }
    $key, $val = $t.Split("=", 2)
    if ($key -eq "CORNERSTONE_UPDATE_TOKEN") { continue }
    $vars[$key] = $val
}
$vars["PYTHONUTF8"] = "1"
$vars["PYTHONIOENCODING"] = "utf-8"
$vars["CORNERSTONE_SERVICE_MODE"] = "1"
$vars["CORNERSTONE_UPDATE_TOKEN"] = $Token.Trim()

# NSSM CLI: each KEY=VALUE as its own argument (do NOT join with `n — that triggers "KEY=VALUE" format error)
$pairs = @($vars.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" })
Write-Host "Setting AppEnvironmentExtra on $ServiceName ..."
Write-Host ($pairs -join " | ")
& $nssm set $ServiceName AppEnvironmentExtra @pairs
if ($LASTEXITCODE -ne 0) {
    throw "nssm set AppEnvironmentExtra failed (exit=$LASTEXITCODE)."
}

# Persist a copy for operators (ACL: Administrators + SYSTEM)
$pd = Join-Path $env:ProgramData "CornerstoneMock"
New-Item -ItemType Directory -Force -Path $pd | Out-Null
$tokenFile = Join-Path $pd "update-token.txt"
[System.IO.File]::WriteAllText($tokenFile, $Token.Trim() + "`n", [Text.UTF8Encoding]::new($false))
try {
    $acl = Get-Acl -LiteralPath $tokenFile
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($id in @("NT AUTHORITY\SYSTEM", "BUILTIN\Administrators")) {
        $rule = New-Object System.Security.AccessControl.FileSystemAccessRule($id, "FullControl", "Allow")
        $acl.AddAccessRule($rule)
    }
    Set-Acl -LiteralPath $tokenFile -AclObject $acl
} catch {
    Write-Warning "Could not tighten ACL on update-token.txt: $_"
}

Write-Host "Restarting $ServiceName ..."
Restart-Service -Name $ServiceName -Force -ErrorAction Stop
Start-Sleep -Seconds 3
Get-Service -Name $ServiceName | Format-Table Name, Status -AutoSize

try {
    $req = [System.Net.HttpWebRequest]::Create("http://127.0.0.1:8080/api/admin/software-update")
    $req.Proxy = [System.Net.GlobalProxySelection]::GetEmptyWebProxy()
    $req.Timeout = 8000
    $resp = $req.GetResponse()
    $sr = New-Object IO.StreamReader($resp.GetResponseStream())
    $body = $sr.ReadToEnd()
    $resp.Close()
    Write-Host $body
    if ($body -notmatch '"tokenConfigured"\s*:\s*true') {
        Write-Warning "Service restarted but tokenConfigured is not true yet."
        exit 2
    }
    Write-Host "OK: tokenConfigured=true"
} catch {
    Write-Warning "Verify API failed: $_"
    exit 3
}
