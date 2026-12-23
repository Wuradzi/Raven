; Inno Setup: встановлення для поточного користувача, без прав адміністратора.
[Setup]
AppId={{6E5B2C0B-7C5E-4E43-9B1B-5E1D6F0A7E21}
AppName=Raven
AppVersion={#Version}
AppPublisher=Raven
AppPublisherURL=https://github.com/Wuradzi/Raven
DefaultDirName={localappdata}\Programs\Raven
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir=..\dist
OutputBaseFilename=Raven-{#Version}-windows-x64-setup
SetupIconFile=..\build\icons\raven.ico
UninstallDisplayIcon={app}\Raven.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "uk"; MessagesFile: "compiler:Languages\Ukrainian.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[InstallDelete]
; Оновлення не має лишати бібліотек попередньої версії.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\Raven\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Raven"; Filename: "{app}\Raven.exe"
Name: "{autodesktop}\Raven"; Filename: "{app}\Raven.exe"; Tasks: desktopicon

[Registry]
; Автозапуск вмикає сама програма; видалення прибирає його.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueName: "Raven"; Flags: dontcreatekey uninsdeletevalue

[Run]
Filename: "{app}\Raven.exe"; Description: "{cm:LaunchProgram,Raven}"; Flags: nowait postinstall skipifsilent
