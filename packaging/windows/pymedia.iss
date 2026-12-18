; Inno Setup script for the PyMedia Windows installer.
; Built by the GitHub workflow after PyInstaller has made dist\PyMedia\:
;   ISCC.exe packaging\windows\pymedia.iss          (version comes from the PYMEDIA_VERSION variable)
;
; Installs for the current user (no administrator password needed), adds Start-menu shortcuts,
; starts the server at sign-in, and keeps your libraries and settings (%LOCALAPPDATA%\PyMedia) on uninstall.

#define AppVersion GetEnv("PYMEDIA_VERSION")
#if AppVersion == ""
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{8F2A6C1E-5B7D-4E3A-9C1F-2D4B6A8E0F13}
AppName=PyMedia
AppVersion={#AppVersion}
AppVerName=PyMedia {#AppVersion}
AppPublisher=PyMedia
DefaultDirName={localappdata}\Programs\PyMedia
DefaultGroupName=PyMedia
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
OutputDir=..\..\dist-installer
OutputBaseFilename=PyMedia-Setup-{#AppVersion}-Windows-x64
SetupIconFile=..\icons\pymedia.ico
UninstallDisplayIcon={app}\PyMedia.exe
UninstallDisplayName=PyMedia
Compression=lzma2/max
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Tasks]
Name: "autostart"; Description: "Start the PyMedia server when I sign in (recommended, so TVs and phones can always reach it)"
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "..\..\dist\PyMedia\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\..\README.md"; DestDir: "{app}"; Flags: ignoreversion isreadme

[INI]
Filename: "{autoprograms}\PyMedia\PyMedia web interface.url"; Section: "InternetShortcut"; Key: "URL"; String: "http://localhost:8420/"
Filename: "{autoprograms}\PyMedia\PyMedia web interface.url"; Section: "InternetShortcut"; Key: "IconFile"; String: "{app}\PyMedia.exe"
Filename: "{autoprograms}\PyMedia\PyMedia web interface.url"; Section: "InternetShortcut"; Key: "IconIndex"; String: "0"

[Icons]
Name: "{autoprograms}\PyMedia\PyMedia"; Filename: "{app}\PyMedia.exe"; Comment: "Watch and listen to your media"
Name: "{autoprograms}\PyMedia\Start PyMedia server"; Filename: "{app}\PyMedia.exe"; Parameters: "--server --log-file"; Comment: "Start the media server if it isn't running"
Name: "{autoprograms}\PyMedia\Uninstall PyMedia"; Filename: "{uninstallexe}"
Name: "{autodesktop}\PyMedia"; Filename: "{app}\PyMedia.exe"; Tasks: desktopicon
Name: "{userstartup}\PyMedia Server"; Filename: "{app}\PyMedia.exe"; Parameters: "--server --log-file"; Tasks: autostart

[Run]
; start the server now, then offer to open the app
Filename: "{app}\PyMedia.exe"; Parameters: "--server --log-file"; Flags: nowait; Tasks: autostart
Filename: "{app}\PyMedia.exe"; Description: "Open PyMedia now"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/F /T /IM PyMedia.exe"; Flags: runhidden; RunOnceId: "StopPyMedia"

[UninstallDelete]
Type: files; Name: "{autoprograms}\PyMedia\PyMedia web interface.url"
Type: dirifempty; Name: "{autoprograms}\PyMedia"
Type: filesandordirs; Name: "{app}\_internal"

[Code]
// Stop a running PyMedia (server or app) before files are replaced during an upgrade.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /T /IM PyMedia.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Sleep(1000);
  Result := '';
end;
