; Inno Setup: iscc /DVersion=0.1.0 packaging\installer.iss
#ifndef Version
  #error Give the version with /DVersion=
#endif

[Setup]
AppId={{6C1C7E53-5B0F-4C0B-9F0E-0C0C0A170001}
AppName=Coconut
AppVersion={#Version}
AppPublisher=Coconut
DefaultDirName={autopf}\Coconut
DefaultGroupName=Coconut
DisableProgramGroupPage=yes
; For the current user: no administrator rights
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.19041
OutputDir=..\build\dist
OutputBaseFilename=Coconut-{#Version}-setup
SetupIconFile=..\build\coconut.ico
UninstallDisplayIcon={app}\Coconut.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Tasks]
Name: desktopicon; Description: "Desktop shortcut"; Flags: unchecked

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\build\dist\Coconut\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\Coconut"; Filename: "{app}\Coconut.exe"
Name: "{autodesktop}\Coconut"; Filename: "{app}\Coconut.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Coconut.exe"; Description: "Open Coconut"; Flags: nowait postinstall skipifsilent

[Code]
procedure CurUninstallStepChanged(Step: TUninstallStep);
begin
  if (Step = usUninstall) and
     DirExists(ExpandConstant('{localappdata}\Coconut\changes')) then
    { Silent uninstalls keep the data }
    if SuppressibleMsgBox('Also delete everything your IHUs have saved, with their snapshots?' + #13#10#13#10 +
        'Your dumps are kept.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then
      DelTree(ExpandConstant('{localappdata}\Coconut\changes'), True, True, True);
end;
