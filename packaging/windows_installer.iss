; Inno Setup script for the 3003-y (built by CI after the CMake build)
#define AppVer "1.0.0"
[Setup]
AppName=3003-y
AppVersion={#AppVer}
AppPublisher=3003-y
DefaultDirName={autopf}\3003-y
DefaultGroupName=3003-y
ArchitecturesInstallIn64BitMode=x64compatible
ArchitecturesAllowed=x64compatible
OutputDir=..\dist
OutputBaseFilename=3003-y-{#AppVer}-windows-setup
Compression=lzma2
SolidCompression=yes
DisableProgramGroupPage=yes

[Types]
Name: "full"; Description: "VST3 plug-in and standalone app"
Name: "custom"; Description: "Custom"; Flags: iscustom

[Components]
Name: "vst3"; Description: "VST3 plug-in"; Types: full custom; Flags: fixed
Name: "app";  Description: "Standalone app"; Types: full

[Files]
Source: "..\build\Y3003y_artefacts\Release\VST3\3003-y.vst3\*"; DestDir: "{commoncf64}\VST3\3003-y.vst3"; Components: vst3; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\build\Y3003y_artefacts\Release\Standalone\3003-y.exe"; DestDir: "{app}"; Components: app; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\3003-y"; Filename: "{app}\3003-y.exe"; Components: app
