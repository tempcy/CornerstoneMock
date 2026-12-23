; Cornerstone Agent 安装程序（Inno Setup 6）
; 由 installer-agent\build-release.ps1 调用。版本号必须与源码 __version__ 相同。

#ifndef StagingRoot
  #define StagingRoot "staging"
#endif

#ifndef OutputDir
  #define OutputDir "dist"
#endif

#define MyAppName "Cornerstone Agent"
#ifndef MyAppVersion
  #define MyAppVersion "0.4.1"
#endif
#ifndef MyBuildId
  #define MyBuildId "dev"
#endif
#define MyAppPublisher "LECO"
#define MyAppId "{{B8E4C1A0-6F22-4C7D-9E31-1A5D0C4E7B20}"

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion} ({#MyBuildId})
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\CornerstoneAgent
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir={#OutputDir}
UsedUserAreasWarning=no
OutputBaseFilename=CornerstoneAgent-Setup-{#MyAppVersion}-{#MyBuildId}
; 6.7.2 的 lzma/lzma2 会在解压中途报数据损坏，改用 zip
Compression=zip
SolidCompression=no
WizardStyle=modern
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
VersionInfoVersion={#MyAppVersion}.0
VersionInfoProductVersion={#MyAppVersion}
VersionInfoProductName={#MyAppName}
VersionInfoCompany={#MyAppPublisher}
SetupLogging=yes

[Languages]
Name: "chinesesimplified"; MessagesFile: "..\installer\languages\ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
; 任务默认勾选；仅需取消勾选时用 Flags: unchecked（6.7 起不再支持 Flags: checked）
Name: "agentservice"; Description: "将 Agent 注册为开机自动启动的系统服务"; GroupDescription: "系统服务:"
Name: "agentuistartup"; Description: "登录时启动 Agent 控制台（系统托盘）"; GroupDescription: "Agent 控制台:"

[Files]
Source: "{#StagingRoot}\Agent\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#StagingRoot}\config\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\installer\tools\nssm.exe"; DestDir: "{app}\tools"; Flags: ignoreversion
Source: "scripts\update-apply.ps1"; DestDir: "{app}\scripts"; Flags: ignoreversion
Source: "scripts\register-agent-service.ps1"; DestDir: "{app}\scripts"; Flags: ignoreversion

[Run]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\scripts\register-agent-service.ps1"" -AppDir ""{app}"" -Action apply -Create"; Flags: runhidden waituntilterminated; Tasks: agentservice; StatusMsg: "正在注册系统服务并配置控制台启停权限..."
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\scripts\register-agent-service.ps1"" -AppDir ""{app}"" -Action apply"; Flags: runhidden waituntilterminated; Tasks: not agentservice; StatusMsg: "正在更新系统服务并配置控制台启停权限..."

[UninstallRun]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\scripts\register-agent-service.ps1"" -AppDir ""{app}"" -Action remove"; Flags: runhidden waituntilterminated; RunOnceId: "RemoveAgentService"

[Icons]
Name: "{group}\Agent 控制台"; Filename: "{app}\cornerstone-agent-ui.exe"; WorkingDir: "{app}"
Name: "{group}\打开运维台"; Filename: "http://127.0.0.1:8090/ui/"
Name: "{group}\Cornerstone Agent"; Filename: "{app}\cornerstone-agent.exe"; Parameters: "run"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "CornerstoneAgentUI"; ValueData: """{app}\cornerstone-agent-ui.exe"""; Flags: uninsdeletevalue; Tasks: agentuistartup

[Code]
procedure StopAgentRuntime;
var
  ResultCode: Integer;
begin
  Exec(ExpandConstant('{sys}\net.exe'), 'stop CornerstoneAgent', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM cornerstone-agent.exe /T', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM cornerstone-agent-ui.exe /T', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Sleep(1000);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then
    StopAgentRuntime;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    StopAgentRuntime;
end;
