; Inno Setup script — builds release\EPUBLibrarian-Setup-<version>.exe
; Compile: ISCC.exe /DMyAppVersion=0.1.0 installer\EPUBLibrarian.iss   (python build/build.py does it)

#ifndef MyAppVersion
  #define MyAppVersion "0.1.0"
#endif
#define MyAppName "EPUB Librarian"
#define MyAppExe "EPUBLibrarian.exe"

[Setup]
AppId={{BF2A2B16-C356-4AEF-9256-F5504C850F1D}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher=Rémi Gladieu
AppPublisherURL=https://github.com/remigl/epubSorter
DefaultDirName={autopf}\EPUB Librarian
DefaultGroupName=EPUB Librarian
DisableProgramGroupPage=yes
; Per-user install by default: no administrator rights needed.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\release
OutputBaseFilename=EPUBLibrarian-Setup-{#MyAppVersion}
SetupIconFile=..\resources\icon.ico
UninstallDisplayIcon={app}\{#MyAppExe}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "french"; MessagesFile: "compiler:Languages\French.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\release\dist\EPUBLibrarian\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"
Name: "{group}\Désinstaller {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExe}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent

; The user's library, configuration and database are never removed by the uninstaller.
