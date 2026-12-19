; Inno Setup script for smpak (run from the repo root after PyInstaller):
;   ISCC.exe /DAppVersion=0.2.0 packaging\windows_installer.iss
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6C1B7E2A-5D0F-4E8B-9A43-2F7C1D9E8B10}
AppName=smpak
AppVersion={#AppVersion}
AppPublisher=MidasWall619
AppPublisherURL=https://github.com/MidasWall619/3003-y
DefaultDirName={autopf}\smpak
DefaultGroupName=smpak
DisableProgramGroupPage=yes
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\dist
OutputBaseFilename=smpak-{#AppVersion}-windows-setup
SetupIconFile=icons\smpak.ico
UninstallDisplayIcon={app}\smpak.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
ChangesAssociations=yes

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "assocspc"; Description: "Open .spc files with smpak"; GroupDescription: "File types:"; Flags: unchecked

[Files]
Source: "..\dist\smpak\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\smpak"; Filename: "{app}\smpak.exe"
Name: "{autodesktop}\smpak"; Filename: "{app}\smpak.exe"; Tasks: desktopicon

[Registry]
Root: HKA; Subkey: "Software\Classes\.spc\OpenWithProgids"; ValueType: string; ValueName: "smpak.spc"; ValueData: ""; Flags: uninsdeletevalue; Tasks: assocspc
Root: HKA; Subkey: "Software\Classes\smpak.spc"; ValueType: string; ValueName: ""; ValueData: "SNES SPC music file"; Flags: uninsdeletekey; Tasks: assocspc
Root: HKA; Subkey: "Software\Classes\smpak.spc\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\smpak.exe,0"; Tasks: assocspc
Root: HKA; Subkey: "Software\Classes\smpak.spc\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\smpak.exe"" ""%1"""; Tasks: assocspc

[Run]
Filename: "{app}\smpak.exe"; Description: "{cm:LaunchProgram,smpak}"; Flags: nowait postinstall skipifsilent
