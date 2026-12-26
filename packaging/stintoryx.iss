; Stintoryx installer (Inno Setup 6). Built by packaging\build.py, which passes AppVersion and SourceDir.
; Per-user install by default (no administrator needed); the driver's data live in %LOCALAPPDATA%\Stintoryx,
; outside the program folder, so updating or uninstalling never touches them.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\build\" + AppVersion + "\run_stintoryx.dist"
#endif

[Setup]
; Never change AppId: it is how an update finds the installed copy.
AppId={{2B264D8C-CFB8-4D18-9C6E-9652C5C4B325}
AppName=Stintoryx
AppVersion={#AppVersion}
AppVerName=Stintoryx {#AppVersion}
AppPublisher=Stintoryx
DefaultDirName={autopf}\Stintoryx
DefaultGroupName=Stintoryx
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputBaseFilename=Stintoryx-Setup-{#AppVersion}
SetupIconFile=stintoryx.ico
WizardSmallImageFile=wizard-small.png
UninstallDisplayIcon={app}\Stintoryx.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
LicenseFile={#SourceDir}\LICENSE.txt
VersionInfoVersion={#AppVersion}

[Languages]
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[CustomMessages]
es.SharedFolder=La carpeta elegida contiene archivos que no son de Stintoryx. Elige una carpeta vacía o la de una instalación de Stintoryx.
en.SharedFolder=The chosen folder holds files that are not part of Stintoryx. Choose an empty folder or an existing Stintoryx installation.

[InstallDelete]
; Exactly the files older versions installed and this one no longer ships. Never a wildcard nor a whole folder
; (tests/test_security_fix_01.py); anything else in the folder belongs to the user.
Type: files; Name: "{app}\python312.dll"
Type: files; Name: "{app}\libcrypto-3.dll"
Type: files; Name: "{app}\libssl-3.dll"
Type: files; Name: "{app}\vcruntime140.dll"
Type: files; Name: "{app}\vcruntime140_1.dll"
Type: files; Name: "{app}\PySide6\msvcp140.dll"
Type: files; Name: "{app}\PySide6\msvcp140_1.dll"
Type: files; Name: "{app}\PySide6\msvcp140_2.dll"
Type: files; Name: "{app}\PySide6\vcruntime140.dll"
Type: files; Name: "{app}\PySide6\vcruntime140_1.dll"
Type: files; Name: "{app}\PySide6\py.typed"
Type: files; Name: "{app}\PySide6\support\generate_pyi.py"
Type: files; Name: "{app}\shiboken6\msvcp140.dll"
Type: files; Name: "{app}\shiboken6\msvcp140_1.dll"
Type: files; Name: "{app}\shiboken6\msvcp140_2.dll"
Type: files; Name: "{app}\shiboken6\msvcp140_codecvt_ids.dll"
Type: files; Name: "{app}\shiboken6\vcruntime140.dll"
Type: files; Name: "{app}\shiboken6\vcruntime140_1.dll"
Type: files; Name: "{app}\shiboken6\py.typed"
Type: files; Name: "{app}\assets\tracks\circuit_de_la_sarthe\README.md"
Type: files; Name: "{app}\assets\tracks\circuit_de_la_sarthe\manifest.json"
Type: files; Name: "{app}\assets\tracks\circuit_de_la_sarthe\sources.md"
Type: files; Name: "{app}\ui\assets\check.svg"
Type: files; Name: "{app}\ui\assets\chevron_down.svg"
Type: files; Name: "{app}\ui\assets\stintoryx.png"
Type: files; Name: "{app}\assets\ui\stintoryx.png"
Type: files; Name: "{app}\PySide6\__pycache__\__init__.cpython-312.opt-2.pyc"
Type: files; Name: "{app}\PySide6\support\__pycache__\__init__.cpython-312.opt-2.pyc"
Type: files; Name: "{app}\PySide6\support\__pycache__\deprecated.cpython-312.opt-2.pyc"
Type: files; Name: "{app}\shiboken6\__pycache__\__init__.cpython-312.opt-2.pyc"
Type: dirifempty; Name: "{app}\PySide6\support\__pycache__"
Type: dirifempty; Name: "{app}\PySide6\__pycache__"
Type: dirifempty; Name: "{app}\shiboken6\__pycache__"
Type: dirifempty; Name: "{app}\ui\assets"
Type: dirifempty; Name: "{app}\ui"

[UninstallDelete]
Type: files; Name: "{app}\PySide6\__pycache__\__init__.cpython-312.opt-2.pyc"
Type: files; Name: "{app}\PySide6\support\__pycache__\__init__.cpython-312.opt-2.pyc"
Type: files; Name: "{app}\PySide6\support\__pycache__\deprecated.cpython-312.opt-2.pyc"
Type: files; Name: "{app}\shiboken6\__pycache__\__init__.cpython-312.opt-2.pyc"
Type: dirifempty; Name: "{app}\PySide6\support\__pycache__"
Type: dirifempty; Name: "{app}\PySide6\__pycache__"
Type: dirifempty; Name: "{app}\shiboken6\__pycache__"
Type: dirifempty; Name: "{app}\PySide6\support"
Type: dirifempty; Name: "{app}\PySide6"
Type: dirifempty; Name: "{app}\shiboken6"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Excludes: "*.pyc, __pycache__"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Stintoryx"; Filename: "{app}\Stintoryx.exe"
Name: "{autodesktop}\Stintoryx"; Filename: "{app}\Stintoryx.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Stintoryx.exe"; Description: "{cm:LaunchProgram,Stintoryx}"; Flags: nowait postinstall skipifsilent

[Code]
{ True when the folder holds no file but the Python caches versions before 0.1.11 could leave after uninstalling. }
function OnlyOwnLeftovers(const Dir: String): Boolean;
var
  F: TFindRec;
begin
  Result := True;
  if FindFirst(Dir + '\*', F) then
  try
    repeat
      if (F.Name <> '.') and (F.Name <> '..') then
      begin
        if (F.Attributes and FILE_ATTRIBUTE_REPARSE_POINT) <> 0 then
          Result := False
        else if (F.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0 then
          Result := OnlyOwnLeftovers(Dir + '\' + F.Name)
        else
          Result := Pos('.cpython-312.opt-2.pyc', F.Name) > 0;
      end;
    until (not Result) or (not FindNext(F));
  finally
    FindClose(F);
  end;
end;

{ Interactive and silent installs alike: nothing is written into a folder that is not Stintoryx's own. }
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Dir: String;
begin
  Result := '';
  Dir := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));
  if FileExists(Dir + '\Stintoryx.exe') and FileExists(Dir + '\unins000.exe') then
    exit;
  if not OnlyOwnLeftovers(Dir) then
    Result := CustomMessage('SharedFolder');
end;
