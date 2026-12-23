# Apply Agent setup with a visible progress window (not fully silent).
# Keeps %APPDATA%\CornerstoneAgent. Spawned independently of the console UI.
param(
    [Parameter(Mandatory = $true)]
    [string]$SetupExe,
    [string]$ServiceName = "CornerstoneAgent",
    [int]$InstallerTimeoutSec = 600,
    [int]$HealthTries = 30,
    [string]$HandshakeFile = ""
)

$ErrorActionPreference = "Stop"

Add-Type -AssemblyName System.Windows.Forms | Out-Null
Add-Type -AssemblyName System.Drawing | Out-Null
[System.Windows.Forms.Application]::EnableVisualStyles()

function Write-UpdateLog {
    param([string]$Message)
    $dir = Join-Path $env:APPDATA "CornerstoneAgent\logs"
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $line = "{0} {1}" -f (Get-Date -Format "o"), $Message
    Add-Content -Path (Join-Path $dir "update.log") -Value $line -Encoding UTF8
}

function Set-UpdateState {
    param([string]$Result, [string]$Action)
    $path = Join-Path $env:APPDATA "CornerstoneAgent\update-state.json"
    $state = @{}
    if (Test-Path -LiteralPath $path) {
        try {
            $parsed = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
            $parsed.PSObject.Properties | ForEach-Object { $state[$_.Name] = $_.Value }
        } catch { }
    }
    $state["last_result"] = $Result
    $state["last_action"] = $Action
    $state["last_check_at"] = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ssK")
    $dir = Split-Path -Parent $path
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $json = $state | ConvertTo-Json
    $tmp = "$path.tmp"
    [System.IO.File]::WriteAllText($tmp, $json, (New-Object System.Text.UTF8Encoding $false))
    Move-Item -LiteralPath $tmp -Destination $path -Force
}

function Test-AgentHealth {
    param([int]$Port)
    try {
        $req = [System.Net.HttpWebRequest]::Create("http://127.0.0.1:$Port/health")
        $req.Proxy = [System.Net.GlobalProxySelection]::GetEmptyWebProxy()
        $req.Timeout = 3000
        $req.ReadWriteTimeout = 3000
        $resp = $req.GetResponse()
        $code = [int]$resp.StatusCode
        $resp.Close()
        return ($code -ge 200 -and $code -lt 400)
    } catch {
        return $false
    }
}

function Write-Handshake {
    param([string]$Path, [string]$Text)
    if (-not $Path) { return }
    $dir = Split-Path -Parent $Path
    if ($dir) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    [System.IO.File]::WriteAllText($Path, $Text, (New-Object System.Text.UTF8Encoding $false))
}

# --- progress UI ---
$form = New-Object System.Windows.Forms.Form
$form.Text = "Cornerstone Agent 更新"
$form.Width = 460
$form.Height = 180
$form.StartPosition = "CenterScreen"
$form.FormBorderStyle = "FixedDialog"
$form.MaximizeBox = $false
$form.MinimizeBox = $false
$form.TopMost = $true

$label = New-Object System.Windows.Forms.Label
$label.Left = 16
$label.Top = 16
$label.Width = 410
$label.Height = 40
$label.Text = "正在准备更新…"
$form.Controls.Add($label)

$bar = New-Object System.Windows.Forms.ProgressBar
$bar.Left = 16
$bar.Top = 70
$bar.Width = 410
$bar.Height = 22
$bar.Minimum = 0
$bar.Maximum = 100
$bar.Value = 0
$bar.Style = "Continuous"
$form.Controls.Add($bar)

$detail = New-Object System.Windows.Forms.Label
$detail.Left = 16
$detail.Top = 105
$detail.Width = 410
$detail.Height = 24
$detail.Text = ""
$form.Controls.Add($detail)

function Set-Progress {
    param([int]$Percent, [string]$Status, [string]$Info = "")
    if ($Percent -lt 0) { $Percent = 0 }
    if ($Percent -gt 100) { $Percent = 100 }
    $bar.Value = $Percent
    $label.Text = $Status
    $detail.Text = $Info
    [System.Windows.Forms.Application]::DoEvents()
}

$form.Show()
[System.Windows.Forms.Application]::DoEvents()

$exitCode = 1
try {
    if (-not (Test-Path -LiteralPath $SetupExe)) {
        Write-UpdateLog "setup missing: $SetupExe"
        Set-Progress 100 "更新失败" "安装包不存在"
        Start-Sleep -Seconds 3
        exit 3
    }

    Write-UpdateLog "update-apply start $SetupExe"
    Write-Handshake -Path $HandshakeFile -Text ("started " + (Get-Date -Format o) + " pid=$PID")
    Set-Progress 5 "正在准备更新" (Split-Path -Leaf $SetupExe)
    Start-Sleep -Milliseconds 400

    Set-Progress 15 "正在停止旧进程与服务" $ServiceName
    foreach ($name in @("cornerstone-agent", "cornerstone-agent-ui")) {
        Get-Process -Name $name -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    }
    $svc = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
    if ($svc -and $svc.Status -ne "Stopped") {
        Stop-Service -Name $ServiceName -Force -ErrorAction SilentlyContinue
        Start-Sleep -Seconds 2
    }
    Write-UpdateLog "stopped old processes/service"

    # /SILENT：显示 Inno 进度条，不逐页询问；勿用 /VERYSILENT（完全无界面）
    Set-Progress 30 "正在安装新版本" "安装程序将显示进度…"
    Write-UpdateLog "launching installer /SILENT"
    $proc = Start-Process -FilePath $SetupExe -ArgumentList "/SILENT /NORESTART /SUPPRESSMSGBOXES /SP-" -PassThru
    $deadline = (Get-Date).AddSeconds($InstallerTimeoutSec)
    while (-not $proc.HasExited) {
        if ((Get-Date) -gt $deadline) {
            Write-UpdateLog "installer timeout after ${InstallerTimeoutSec}s; killing pid=$($proc.Id)"
            try { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue } catch { }
            Start-Service -Name $ServiceName -ErrorAction SilentlyContinue
            Set-UpdateState -Result "installer timeout" -Action "error"
            Set-Progress 100 "更新失败" "安装超时"
            Start-Sleep -Seconds 4
            exit 4
        }
        $elapsed = [math]::Max(0, ((Get-Date) - $proc.StartTime).TotalSeconds)
        $approx = [math]::Min(80, 30 + [int]($elapsed / [math]::Max(1, $InstallerTimeoutSec) * 50))
        Set-Progress $approx "正在安装新版本" ("安装程序运行中… {0:N0}s" -f $elapsed)
        Start-Sleep -Milliseconds 400
    }
    $installerExit = [int]$proc.ExitCode
    Write-UpdateLog "installer exit=$installerExit"
    if ($installerExit -ne 0) {
        Start-Service -Name $ServiceName -ErrorAction SilentlyContinue
        Set-UpdateState -Result "installer exit $installerExit" -Action "error"
        Set-Progress 100 "更新失败" "安装程序退出码 $installerExit"
        Start-Sleep -Seconds 5
        exit 2
    }

    # 静默升级后再次套用服务注册脚本，确保交互用户具备启停权限（控制台可重启）。
    $appDir = "C:\Program Files\CornerstoneAgent"
    $register = Join-Path $appDir "scripts\register-agent-service.ps1"
    if (Test-Path -LiteralPath $register) {
        Set-Progress 82 "正在配置服务启停权限" "register-agent-service"
        Write-UpdateLog "re-apply service ACL via register-agent-service.ps1"
        $reg = Start-Process -FilePath "powershell.exe" -ArgumentList @(
            "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", $register,
            "-AppDir", $appDir,
            "-Action", "apply"
        ) -Wait -PassThru -WindowStyle Hidden
        Write-UpdateLog "register-agent-service exit=$($reg.ExitCode)"
    }

    Set-Progress 85 "正在启动服务并检查健康" "port probe"
    $svc = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
    if ($svc -and $svc.Status -ne "Running") {
        Start-Service -Name $ServiceName -ErrorAction SilentlyContinue
        Start-Sleep -Seconds 2
    }

    $port = 8090
    $config = Join-Path $env:APPDATA "CornerstoneAgent\cornerstone-agent.config.json"
    if (Test-Path -LiteralPath $config) {
        try {
            $cfg = Get-Content -LiteralPath $config -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($cfg.orchestrator.listen_port) { $port = [int]$cfg.orchestrator.listen_port }
        } catch { }
    }

    $healthy = $false
    for ($i = 0; $i -lt $HealthTries; $i++) {
        Set-Progress (85 + [int](15 * ($i + 1) / $HealthTries)) "正在启动服务并检查健康" ("http://127.0.0.1:$port/health  ($($i+1)/$HealthTries)")
        if (Test-AgentHealth -Port $port) {
            $healthy = $true
            break
        }
        Start-Sleep -Seconds 2
    }

    if (-not $healthy) {
        Write-UpdateLog "health check failed on port $port"
        Set-UpdateState -Result "installed but health check failed" -Action "installed_unhealthy"
        Set-Progress 100 "安装完成但健康检查未通过" "请手动打开控制台或查看服务"
        Start-Sleep -Seconds 5
        exit 1
    }

    Write-UpdateLog "update succeeded"
    Set-UpdateState -Result "updated" -Action "updated"
    Set-Progress 100 "更新成功" "配置与数据库已保留"
    Start-Sleep -Seconds 2
    $exitCode = 0
}
catch {
    Write-UpdateLog ("update-apply error: " + $_.Exception.Message)
    Set-UpdateState -Result ("update-apply error: " + $_.Exception.Message) -Action "error"
    Set-Progress 100 "更新失败" $_.Exception.Message
    Start-Sleep -Seconds 5
    $exitCode = 5
}
finally {
    try { $form.Close() } catch { }
}

exit $exitCode
