#define MyAppName "Bubble Dock"
#define MyAppVersion "1.2.1"
#define MyAppPublisher "Bubble Dock"
#define MyAppExeName "BubbleDock.exe"

[Setup]
AppId={{B7E2C4A1-9D3F-4E6A-8C5B-2F1A9E7D3C6B}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\Bubble Dock
DefaultGroupName=Bubble Dock
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=dist
OutputBaseFilename=BubbleDockSetup
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："; Flags: checkedonce

[Files]
Source: "dist\BubbleDock\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Bubble Dock"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\卸载 Bubble Dock"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Bubble Dock"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "启动 Bubble Dock"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\{#MyAppExeName}"; Parameters: "--restore"; Flags: runhidden waituntilterminated; RunOnceId: "RestoreIcons"
