; Makes the installer from the packed program:
;   iscc /DVersion=1.2.3 /DSource=dist\PDFGlot /DOutput=dist packaging\installer.iss
; ChineseTraditional.isl must be next to this file, the workflow "package" downloads it.

[Setup]
; Never change the id, Windows finds the installed version with it
AppId={{6C0E7B52-3F0B-4C55-9B7E-2D3A4E1F8A90}
AppName=PDFGlot
AppVersion={#Version}
AppVerName=PDFGlot {#Version}
AppPublisher=PDFGlot
AppPublisherURL=https://github.com/zhao-rui-NB/pdfglot-translate
DefaultDirName={autopf}\PDFGlot
DisableProgramGroupPage=yes
; Only for the person who installs it, so Windows does not ask for an administrator
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#SourcePath}\..\{#Output}
OutputBaseFilename=PDFGlot-{#Version}-windows-setup
SetupIconFile=..\desktop\pdfglot_desktop\pdfglot.ico
UninstallDisplayIcon={app}\PDFGlot.exe
WizardStyle=modern
Compression=lzma2
SolidCompression=yes
CloseApplications=yes

[Languages]
Name: "zh"; MessagesFile: "ChineseTraditional.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[InstallDelete]
; Parts of an older version must not stay
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\licences"

[Files]
Source: "..\{#Source}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\PDFGlot"; Filename: "{app}\PDFGlot.exe"
Name: "{autodesktop}\PDFGlot"; Filename: "{app}\PDFGlot.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\PDFGlot.exe"; Description: "{cm:LaunchProgram,PDFGlot}"; Flags: nowait postinstall skipifsilent
