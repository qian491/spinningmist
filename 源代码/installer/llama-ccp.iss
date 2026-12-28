; Spinning Mist (llama-ccp) - Inno Setup installer script (Windows ARM64)
#define MyAppName "Spinning Mist"
#define MyAppVersion "0.10.0"
#define MyAppPublisher "Spinning Mist"
#define MyAppExeName "runtime\electron.exe"

[Setup]
AppId={{A6D0B5F2-5C3E-4B77-9C2D-8E4F1A6B7C90}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\llama-ccp
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
UsePreviousGroup=no
PrivilegesRequired=lowest
OutputDir=..\dist-installer
OutputBaseFilename=SpinningMist-Setup-{#MyAppVersion}
SetupIconFile=..\desktop\assets\icon.ico
UninstallDisplayIcon={app}\llama-ccp.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=arm64
ArchitecturesInstallIn64BitMode=arm64
VersionInfoVersion=0.10.0.0
VersionInfoProductName={#MyAppName}
VersionInfoDescription={#MyAppName} 安装程序
VersionInfoCompany={#MyAppPublisher}

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："; Flags: checkedonce

[Files]
Source: "..\build\installer-stage\runtime\*"; DestDir: "{app}\runtime"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\build\installer-stage\backend\*"; DestDir: "{app}\backend"; Excludes: "projects\*"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\build\installer-stage\backend\projects\*"; DestDir: "{app}\backend\projects"; Flags: onlyifdoesntexist recursesubdirs createallsubdirs uninsneveruninstall
Source: "..\build\installer-stage\llama-ccp.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "launch-installed.cmd"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Parameters: """{app}\runtime\resources\app"""; WorkingDir: "{app}\runtime"; IconFilename: "{app}\llama-ccp.ico"; Comment: "Spinning Mist 系列本地小说创作台：2000 字章节、剧情分叉、多模型路由、地形 3DGS、本地模型自动扫描"
Name: "{group}\卸载 {#MyAppName}"; Filename: "{uninstallexe}"; IconFilename: "{app}\llama-ccp.ico"; Comment: "卸载 {#MyAppName}"
Name: "{userdesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Parameters: """{app}\runtime\resources\app"""; WorkingDir: "{app}\runtime"; IconFilename: "{app}\llama-ccp.ico"; Tasks: desktopicon; Comment: "Spinning Mist 系列本地小说创作台"

[Run]
Filename: "{app}\{#MyAppExeName}"; Parameters: """{app}\runtime\resources\app"""; WorkingDir: "{app}\runtime"; Description: "立即启动 Spinning Mist"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\backend\logs"
Type: dirifempty; Name: "{app}\backend\models"

[Code]
procedure UpdateRuntimeConfig();
var
  ConfigPath, Content, BackendEscaped: string;
begin
  ConfigPath := ExpandConstant('{app}\runtime\resources\app\runtime-config.json');
  BackendEscaped := ExpandConstant('{app}\backend');
  StringChangeEx(BackendEscaped, '\', '\\', True);
  Content := '{"backendDir": "' + BackendEscaped + '", "arch": "arm64", "electron": "45.8.2", "installed": true}' + #13#10;
  if not SaveStringToFile(ConfigPath, Content, False) then
    MsgBox('无法写入 runtime-config.json，请检查安装目录权限。', mbError, MB_OK);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then UpdateRuntimeConfig();
end;
