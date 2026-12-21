; Setup.exe cai cho tai khoan hien tai, khong can quyen Admin luc cai.
; Cau hinh/log nam canh TNGH-Tool.exe trong thu muc cai va khong bi xoa khi cai de hay go.
#ifndef AppSha
  #define AppSha "local"
#endif
[Setup]
AppId=TNGH-Tool-Frida-7C2E91
AppName=TNGH-Tool
AppVersion=1.0.0-{#AppSha}
DefaultDirName={localappdata}\Programs\TNGH-Tool
DefaultGroupName=TNGH-Tool
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.19041
OutputDir=..\.build-exe
OutputBaseFilename=TNGH-Tool-Setup-{#AppSha}
Compression=lzma2/fast
SolidCompression=yes
UninstallDisplayIcon={app}\TNGH-Tool.exe
CloseApplications=yes

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\.build-exe\dist\TNGH-Tool\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Tasks]
Name: "desktopicon"; Description: "Tao bieu tuong tren Desktop"

[Icons]
Name: "{group}\TNGH-Tool"; Filename: "{app}\TNGH-Tool.exe"
Name: "{userdesktop}\TNGH-Tool"; Filename: "{app}\TNGH-Tool.exe"; Tasks: desktopicon
