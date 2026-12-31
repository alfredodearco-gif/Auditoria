; Inno Setup 6. Se instala solo para el usuario actual, sin permisos de administrador.
#ifndef Version
  #define Version "1.0.0"
#endif

[Setup]
AppId={{6E0D2B1C-7C4A-4E1B-9C35-3F2A8D51B7E4}
AppName=Editor PDF
AppVersion={#Version}
DefaultDirName={localappdata}\Programs\EditorPDF
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=EditorPDF-Instalador
SetupIconFile=icono.ico
UninstallDisplayIcon={app}\EditorPDF.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ChangesAssociations=yes
CloseApplications=yes

[Languages]
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "escritorio"; Description: "Crear un acceso directo en el escritorio"
Name: "abrircon"; Description: "Ofrecer Editor PDF en «Abrir con» para los archivos PDF"

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\EditorPDF\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs

[Icons]
Name: "{autoprograms}\Editor PDF"; Filename: "{app}\EditorPDF.exe"
Name: "{autodesktop}\Editor PDF"; Filename: "{app}\EditorPDF.exe"; Tasks: escritorio

[Registry]
Root: HKCU; Subkey: "Software\Classes\EditorPDF.Documento"; ValueType: string; ValueData: "Documento PDF"; Flags: uninsdeletekey; Tasks: abrircon
Root: HKCU; Subkey: "Software\Classes\EditorPDF.Documento\DefaultIcon"; ValueType: string; ValueData: "{app}\EditorPDF.exe,0"; Tasks: abrircon
Root: HKCU; Subkey: "Software\Classes\EditorPDF.Documento\shell\open\command"; ValueType: string; ValueData: """{app}\EditorPDF.exe"" ""%1"""; Tasks: abrircon
Root: HKCU; Subkey: "Software\Classes\.pdf\OpenWithProgids"; ValueType: string; ValueName: "EditorPDF.Documento"; ValueData: ""; Flags: uninsdeletevalue; Tasks: abrircon

[Run]
Filename: "{app}\EditorPDF.exe"; Description: "Abrir Editor PDF"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{localappdata}\EditorPDF"
