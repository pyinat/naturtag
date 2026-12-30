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
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
; Notify other processes of PATH changes (see [Registry] section)
ChangesEnvironment=yes

[Files]
Source: "dist\naturtag\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Tasks]
Name: addtopath; Description: "Add nt CLI to PATH"; GroupDescription: "Command-line tools:"

[Registry]
Root: HKLM; Subkey: "SYSTEM\CurrentControlSet\Control\Session Manager\Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{app}"; Check: NeedsAddPath('{app}'); Tasks: addtopath

[Code]
const
  EnvironmentKey = 'SYSTEM\CurrentControlSet\Control\Session Manager\Environment';

{ Windows paths are case-insensitive, so compare in upper case }
function NeedsAddPath(Param: string): boolean;
var
  OrigPath: string;
begin
  if not RegQueryStringValue(HKEY_LOCAL_MACHINE, EnvironmentKey, 'Path', OrigPath)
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
  if not RegQueryStringValue(HKEY_LOCAL_MACHINE, EnvironmentKey, 'Path', OrigPath)
  then
    exit;
  OrigPath := ';' + OrigPath + ';';
  Index := Pos(';' + UpperCase(Param) + ';', UpperCase(OrigPath));
  if Index = 0 then
    exit;
  Delete(OrigPath, Index, Length(Param) + 1);
  OrigPath := Copy(OrigPath, 2, Length(OrigPath) - 2);
  RegWriteExpandStringValue(HKEY_LOCAL_MACHINE, EnvironmentKey, 'Path', OrigPath);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    RemovePath(ExpandConstant('{app}'));
end;

[Icons]
Name: "{group}\Naturtag"; Filename: "{app}\naturtag.exe"; IconFilename: "{app}\_internal\assets\icons\logo.ico"; Comment: "A tool for tagging image files with iNaturalist taxonomy & observation metadata"
Name: "{group}\Uninstall Naturtag"; Filename: "{uninstallexe}"
