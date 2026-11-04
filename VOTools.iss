; Instalador de VOTools (Inno Setup 7; también compila con el 6).
; Antes: COMPILAR_APP.bat (genera dist\VOTools\). Después abrir este fichero en
; Inno Setup y Compile -> Output\VOTools_Setup.exe. Ver EMPAQUETADO_VOTools.md.
; La versión tiene que coincidir con vo_tools/__init__.py (__version__).

#define AppName "VOTools"
#define AppVersion "1.6.1"

[Setup]
AppId={{73B7C415-589D-4914-AB7C-5505BF554FB5}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Recomotor
; Por usuario, sin pedir permisos de administrador.
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\{#AppName}
DisableProgramGroupPage=yes
OutputDir=Output
OutputBaseFilename=VOTools_Setup
SetupIconFile=assets\votools.ico
UninstallDisplayIcon={app}\VOTools.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "escritorio"; Description: "Crear un acceso directo en el escritorio"; GroupDescription: "Accesos directos:"

[InstallDelete]
; Al instalar encima de una versión anterior, no dejar librerías viejas.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\VOTools\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\VOTools.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\VOTools.exe"; Tasks: escritorio

[Run]
Filename: "{app}\VOTools.exe"; Description: "Abrir VOTools"; Flags: nowait postinstall skipifsilent
; Actualización desde la app (/SILENT): volver a abrirla al acabar.
Filename: "{app}\VOTools.exe"; Flags: nowait; Check: WizardSilent
