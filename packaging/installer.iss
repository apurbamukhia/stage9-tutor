; Inno Setup script - builds Stage9Tutor-Setup-<version>.exe from the PyInstaller folder.
;
; UPGRADES: run the new installer over an existing installation - no uninstall needed.
; The AppId below must NEVER change: it is how Windows and Inno Setup recognise the
; existing installation and upgrade it in place (same folder, same shortcuts).
;
; Student data, repositories, sessions, backups and settings live separately in
; %LOCALAPPDATA%\Stage9Tutor and are never touched by installing, upgrading or uninstalling.
; On first start after an upgrade the app backs up the databases and then migrates them.

#define AppName "Stage 9 Tutor"
#define AppVersion "0.10.0"
#define AppExe "Stage9Tutor.exe"

[Setup]
AppId={{6B0E3B8C-2E1F-4A34-9C5D-7A1D3E9F5B21}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
VersionInfoVersion={#AppVersion}.0
VersionInfoProductVersion={#AppVersion}
AppPublisher=Stage 9 Tutor
DefaultDirName={localappdata}\Programs\Stage 9 Tutor
DefaultGroupName={#AppName}
UsePreviousAppDir=yes
UsePreviousGroup=yes
UsePreviousTasks=yes
DisableDirPage=auto
DisableProgramGroupPage=auto
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\dist\installer
OutputBaseFilename=Stage9Tutor-Setup-{#AppVersion}
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
; Qt 6.8 supports Windows 10 version 1809 (build 17763) and later, and Windows 11.
MinVersion=10.0.17763
CloseApplications=yes
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[InstallDelete]
; Remove the previous version's program libraries before copying the new ones, so no stale
; files are left behind. This is the program folder only - user data is elsewhere.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\Stage9Tutor\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Start {#AppName} now"; Flags: nowait postinstall skipifsilent
; In-app updates run this installer silently; reopen the app when it finishes.
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: WizardSilent

[Messages]
FinishedLabel=Setup has installed [name] on your computer.%n%nYour learning records, repositories, sessions and settings are stored separately in your Windows user folder (AppData\Local\Stage9Tutor) and are kept when you upgrade or uninstall.

[Code]
const
  UninstKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{6B0E3B8C-2E1F-4A34-9C5D-7A1D3E9F5B21}_is1';

function PreviousVersion(): String;
var
  V: String;
begin
  Result := '';
  if RegQueryStringValue(HKCU, UninstKey, 'DisplayVersion', V) then
    Result := V
  else if RegQueryStringValue(HKLM, UninstKey, 'DisplayVersion', V) then
    Result := V;
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo,
  MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
var
  Prev: String;
begin
  Prev := PreviousVersion();
  if Prev <> '' then
    Result := 'Upgrade from version ' + Prev + ' to {#AppVersion}' + NewLine +
      Space + 'No need to uninstall first. Your learning records, repositories, sessions and' + NewLine +
      Space + 'settings are kept. The app backs up its data before updating the database.' + NewLine + NewLine
  else
    Result := 'New installation of version {#AppVersion}' + NewLine + NewLine;
  if MemoDirInfo <> '' then
    Result := Result + MemoDirInfo + NewLine + NewLine;
  if MemoGroupInfo <> '' then
    Result := Result + MemoGroupInfo + NewLine + NewLine;
  if MemoTasksInfo <> '' then
    Result := Result + MemoTasksInfo;
end;
