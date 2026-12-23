# Bridge 推送更新的后备启动器：仅以当前用户打开完整安装向导。
# 不预停服务/杀 UI——由 Inno 检测旧版 → 卸载（关 UI/停服务）→ 再装新版。
param(
    [Parameter(Mandatory = $true)]
    [string]$SetupExe,
    [string]$StatusFile = ""
)

$ErrorActionPreference = "Stop"

function Write-UpdateLog {
    param([string]$Message)
    $dir = Join-Path $env:ProgramData "CornerstoneMock\logs"
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $line = "{0} {1}" -f (Get-Date -Format "o"), $Message
    Add-Content -Path (Join-Path $dir "update-apply.log") -Value $line -Encoding UTF8
}

function Write-StatusFile {
    param([string]$Phase, [string]$Message, [bool]$Ok = $true, [object]$ExitCode = $null)
    if (-not $StatusFile) { return }
    $dir = Split-Path -Parent $StatusFile
    if ($dir) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    $obj = [ordered]@{
        phase       = $Phase
        ok          = $Ok
        message     = $Message
        exit_code   = $ExitCode
        updated_at  = (Get-Date).ToString("yyyy-MM-ddTHH:mm:ssK")
        setup_name  = (Split-Path -Leaf $SetupExe)
    }
    $json = ($obj | ConvertTo-Json -Compress)
    $tmp = "$StatusFile.tmp"
    [System.IO.File]::WriteAllText($tmp, $json + "`n", (New-Object System.Text.UTF8Encoding $false))
    Move-Item -LiteralPath $tmp -Destination $StatusFile -Force
}

if (-not (Test-Path -LiteralPath $SetupExe)) {
    Write-UpdateLog "setup missing: $SetupExe"
    Write-StatusFile -Phase "error" -Message "安装包不存在" -Ok $false
    exit 3
}

Write-UpdateLog "update-apply launch interactive as user=$env:USERNAME setup=$SetupExe"
Write-StatusFile -Phase "installing" -Message "已打开安装向导（当前用户）；请按提示卸载旧版后再安装"

# 清残留 Setup，避免双开
try {
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -like 'CornerstoneMock-Setup*.exe' -and $_.ProcessId -ne $PID } |
        ForEach-Object {
            Write-UpdateLog "killing leftover setup pid=$($_.ProcessId)"
            Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
        }
} catch { }

Remove-Item Env:CORNERSTONE_UPDATE_SILENT -ErrorAction SilentlyContinue
$proc = Start-Process -FilePath $SetupExe -PassThru -WorkingDirectory (Split-Path -Parent $SetupExe)
if (-not $proc) {
    Write-StatusFile -Phase "error" -Message "无法启动安装向导" -Ok $false
    exit 5
}
Write-UpdateLog "installer started pid=$($proc.Id) (not waiting; wizard is interactive)"
Write-StatusFile -Phase "installing" -Message "安装向导已启动，请按界面操作" -Ok $true -ExitCode $null
exit 0
