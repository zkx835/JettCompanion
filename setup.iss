#define AppName "捷风桌宠 Jett Companion"
#define AppVersion "1.0.0"
[Setup]
AppId={{E7F4C1AB-6229-4DB0-88DD-559424B35E68}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Jett Companion
DefaultDirName={localappdata}\Programs\JettCompanion
DefaultGroupName=Jett Companion
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir=candidate
OutputBaseFilename=JettCompanion-1.0.0-Windows-x64-Setup
SetupIconFile=src\jett.ico
UninstallDisplayIcon={app}\JettCompanion.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupLogging=yes
CloseApplications=yes
RestartApplications=no
ChangesAssociations=no
VersionInfoVersion=1.0.0.0
VersionInfoDescription=Jett Companion Setup
InfoBeforeFile=使用说明.txt

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "快捷方式："; Flags: unchecked

[Files]
Source: "app\JettCompanion\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "使用说明.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\JettCompanion.exe"; WorkingDir: "{app}"
Name: "{group}\卸载 Jett Companion"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\JettCompanion.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\JettCompanion.exe"; Description: "启动捷风桌宠"; Flags: nowait postinstall skipifsilent

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var Command: string;
begin
  if CurUninstallStep = usUninstall then begin
    if RegQueryStringValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'JettCompanion', Command) then
      if Pos(Lowercase(ExpandConstant('{app}\JettCompanion.exe')), Lowercase(Command)) > 0 then
        RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'JettCompanion');
  end;
end;
