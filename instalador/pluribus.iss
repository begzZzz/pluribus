; Instalador do Pluribus (Inno Setup 6). Quem chama é o construir.ps1, que passa Versao e Origem.
; Instala só para o usuário atual, sem pedir administrador.

#ifndef Versao
  #error Rode o construir.ps1
#endif

[Setup]
AppId={{6F1C2B7E-3B0A-4E0C-9C56-7A1D5E2F8B41}
AppName=Pluribus
AppVersion={#Versao}
AppPublisher=begzzZ
AppCopyright=Copyright 2026 begzzZ
VersionInfoVersion={#Versao}
DefaultDirName={localappdata}\Programs\Pluribus
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir={#Origem}\..
OutputBaseFilename=Pluribus-Instalador-{#Versao}
SetupIconFile={#Origem}\pluribus.ico
UninstallDisplayIcon={app}\pluribus.ico
UninstallDisplayName=Pluribus
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "pt"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; Ao atualizar: nada da versão anterior do Pluribus e do Qt fica misturado. Os componentes de voz ficam.
Type: filesandordirs; Name: "{app}\python\Lib\site-packages\pluribus"
Type: filesandordirs; Name: "{app}\python\Lib\site-packages\pluribus-*.dist-info"
Type: filesandordirs; Name: "{app}\python\Lib\site-packages\PySide6"
Type: filesandordirs; Name: "{app}\python\Lib\site-packages\shiboken6"

[Files]
Source: "{#Origem}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\Pluribus"; Filename: "{app}\python\pythonw.exe"; Parameters: "-s -m pluribus.desktop"; WorkingDir: "{app}"; IconFilename: "{app}\pluribus.ico"; AppUserModelID: "Pluribus.Desktop"
Name: "{userdesktop}\Pluribus"; Filename: "{app}\python\pythonw.exe"; Parameters: "-s -m pluribus.desktop"; WorkingDir: "{app}"; IconFilename: "{app}\pluribus.ico"; AppUserModelID: "Pluribus.Desktop"; Tasks: desktopicon

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "-s -m pluribus.desktop"; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,Pluribus}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Só o programa. O cérebro, as conversas e as configurações da pessoa ficam onde estão.
Type: filesandordirs; Name: "{app}"
