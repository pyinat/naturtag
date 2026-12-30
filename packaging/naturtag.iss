; Inno Setup script for Naturtag
; Build with: iscc /DAppVersion=<version> packaging\naturtag.iss

#ifndef AppVersion
  #error "AppVersion must be defined via /DAppVersion=x.y.z"
#endif

[Setup]
AppId={{01329D81-576C-42FE-9850-9C4C03F161FB}
AppName=Naturtag
AppVersion={#AppVersion}
AppPublisher=Jordan Cook
AppPublisherURL=https://naturtag.readthedocs.io
AppSupportURL=https://naturtag.readthedocs.io
AppCopyright=Copyright (C) 2026 Jordan Cook
; {autopf} resolves to Program Files for admin installs, or the user's Programs dir otherwise
DefaultDirName={autopf}\Naturtag
DefaultGroupName=Naturtag
UninstallDisplayIcon={app}\_internal\assets\icons\logo.ico
; SourceDir is relative to the .iss file location; set to repo root
SourceDir=..
SetupIconFile=assets\icons\logo.ico
OutputDir=dist
OutputBaseFilename=naturtag-installer
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Default to a per-user install (no admin required), with an option to install for all users
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
; Notify other processes of PATH changes (see [Registry] section)
ChangesEnvironment=yes

[InstallDelete]
; Remove bundled files from a previous version before upgrading, so stale libraries and Qt plugins
; aren't left behind
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\naturtag\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Tasks]
Name: addtopath; Description: "Add nt CLI to PATH"; GroupDescription: "Command-line tools:"

[Registry]
; HKA is HKLM for all-users installs, or HKCU for per-user installs
Root: HKA; Subkey: "{code:EnvironmentKey}"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{app}"; Check: NeedsAddPath('{app}'); Tasks: addtopath

[Code]
{ PATH is system-wide (HKLM) for all-users installs, or per-user (HKCU) for per-user installs }
function EnvironmentRootKey: Integer;
begin
  if IsAdminInstallMode then
    Result := HKEY_LOCAL_MACHINE
  else
    Result := HKEY_CURRENT_USER;
end;

function EnvironmentKey(Param: string): string;
begin
  if IsAdminInstallMode then
    Result := 'SYSTEM\CurrentControlSet\Control\Session Manager\Environment'
  else
    Result := 'Environment';
end;

{ Windows paths are case-insensitive, so compare in upper case }
function NeedsAddPath(Param: string): boolean;
var
  OrigPath: string;
begin
  if not RegQueryStringValue(EnvironmentRootKey, EnvironmentKey(''), 'Path', OrigPath)
  then begin
    Result := True;
    exit;
  end;
  Param := UpperCase(ExpandConstant(Param));
  Result := Pos(';' + Param + ';', ';' + UpperCase(OrigPath) + ';') = 0;
end;

{ Remove the app directory from PATH on uninstall }
procedure RemovePath(Param: string);
var
  OrigPath: string;
  Index: Integer;
begin
  if not RegQueryStringValue(EnvironmentRootKey, EnvironmentKey(''), 'Path', OrigPath)
  then
    exit;
  OrigPath := ';' + OrigPath + ';';
  Index := Pos(';' + UpperCase(Param) + ';', UpperCase(OrigPath));
  if Index = 0 then
    exit;
  Delete(OrigPath, Index, Length(Param) + 1);
  OrigPath := Copy(OrigPath, 2, Length(OrigPath) - 2);
  RegWriteExpandStringValue(EnvironmentRootKey, EnvironmentKey(''), 'Path', OrigPath);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    RemovePath(ExpandConstant('{app}'));
end;

[Icons]
Name: "{group}\Naturtag"; Filename: "{app}\naturtag.exe"; IconFilename: "{app}\_internal\assets\icons\logo.ico"; Comment: "A tool for tagging image files with iNaturalist taxonomy & observation metadata"
Name: "{group}\Uninstall Naturtag"; Filename: "{uninstallexe}"
