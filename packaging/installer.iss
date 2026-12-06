; Inno Setup script - builds CamJr-Setup-<version>.exe (CamJrStudio-Setup-... for the Studio) from the PyInstaller folder.
;
; UPGRADES: run the new installer over an existing installation - no uninstall needed.
; The AppId below must NEVER change: it is how Windows and Inno Setup recognise the
; existing installation and upgrade it in place (same folder, same shortcuts).
;
; Student data, repositories, sessions, backups and settings live separately in
; %LOCALAPPDATA%\CamJr and are never touched by installing, upgrading or uninstalling.
; On first start after an upgrade the app backs up the databases and then migrates them.

; v0.11.0: two products. ISCC /DEdition=studio builds CamJr Studio (its own AppId, folder and data);
; without it, CamJr is built and keeps the AppId every installed computer already has.
#ifndef Edition
  #define Edition "student"
#endif
; Release R (6 Dec 2026): the products are now CamJr and CamJr Studio. Their AppIds below are the SAME as before (changing
; them would break updates). LegacyKey / OldName / PrevName are the names the previous releases used, so an upgrade can
; remove the old program file and the old Start menu and desktop shortcuts.
#if Edition == "studio"
  #define AppName "CamJr Studio"
  #define OldName "Stage 9 Studio"
  #define PrevName "Kagay Jr Studio"
  #define LegacyKey "Stage9Studio"
  #define AppKey "CamJrStudio"
  #define AppGuidPlain "EC358712-8909-40D8-9142-9FD0612F008B"
  #define AppGuid "{{EC358712-8909-40D8-9142-9FD0612F008B}"
#else
  #define AppName "CamJr"
  #define OldName "Stage 9 Tutor"
  #define PrevName "Kagay Jr"
  #define LegacyKey "Stage9Tutor"
  #define AppKey "CamJr"
  #define AppGuidPlain "6B0E3B8C-2E1F-4A34-9C5D-7A1D3E9F5B21"
  #define AppGuid "{{6B0E3B8C-2E1F-4A34-9C5D-7A1D3E9F5B21}"
#endif
#define AppVersion "0.16.9"
#define AppExe AppKey + ".exe"

[Setup]
AppId={#AppGuid}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
VersionInfoVersion={#AppVersion}.0
VersionInfoProductVersion={#AppVersion}
AppPublisher=Edtonic
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
UsePreviousAppDir=yes
; The Start menu entry follows the product name (CamJr); the entries of earlier names are removed below.
UsePreviousGroup=no
UsePreviousTasks=yes
DisableDirPage=auto
DisableProgramGroupPage=auto
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\dist\installer
OutputBaseFilename={#AppKey}-Setup-{#AppVersion}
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
; Renames (v0.16.0, release R): remove the previous program file and the Start menu entry and desktop shortcut of the
; earlier names, so only the new name shows. The program folder, AppId and data are not touched: an installed copy keeps its
; folder, and the app copies its data folder to the new name on first start (the old data folder is left alone).
Type: files; Name: "{app}\{#LegacyKey}.exe"
Type: filesandordirs; Name: "{autoprograms}\{#OldName}"
Type: filesandordirs; Name: "{userprograms}\{#OldName}"
Type: files; Name: "{userdesktop}\{#OldName}.lnk"
Type: files; Name: "{autodesktop}\{#OldName}.lnk"
Type: filesandordirs; Name: "{autoprograms}\{#PrevName}"
Type: filesandordirs; Name: "{userprograms}\{#PrevName}"
Type: files; Name: "{userdesktop}\{#PrevName}.lnk"
Type: files; Name: "{autodesktop}\{#PrevName}.lnk"

[Files]
Source: "..\dist\{#AppKey}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Start {#AppName} now"; Flags: nowait postinstall skipifsilent
; In-app updates run this installer silently; reopen the app when it finishes.
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: WizardSilent

[Messages]
FinishedLabel=Setup has installed [name] on your computer.%n%nYour learning records, repositories, sessions and settings are stored separately in your Windows user folder (AppData\Local\{#AppKey}) and are kept when you upgrade or uninstall.

[Code]
const
  UninstKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{{#AppGuidPlain}}_is1';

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
