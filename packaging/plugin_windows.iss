; smpak Engine plug-in installer (VST3 + standalone). Run after building plugin/ with CMake:
;   ISCC.exe packaging\plugin_windows.iss
#define AppVersion "0.4.0"
#define Art "..\build-plugin\SmpakEngine_artefacts\Release"

[Setup]
AppId={{9E3D41C2-7B5A-4F10-8C6E-1A2B3C4D5E6F}
AppName=smpak Engine
AppVersion={#AppVersion}
AppPublisher=MidasWall619
DefaultDirName={autopf}\smpak Engine
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=smpak-Engine-{#AppVersion}-windows-setup
SetupIconFile=icons\smpak.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Files]
Source: "{#Art}\VST3\smpak Engine.vst3\*"; DestDir: "{commoncf64}\VST3\smpak Engine.vst3"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "{#Art}\Standalone\smpak Engine.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\smpak Engine"; Filename: "{app}\smpak Engine.exe"
