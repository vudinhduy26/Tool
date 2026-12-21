[Setup]
AppId=TNGHOffline-51A4C4B7
AppName=TNGH Offline
AppVersion=1.0.12
DefaultDirName={localappdata}\Programs\TNGHOffline
DefaultGroupName=TNGH Offline
PrivilegesRequired=lowest
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
MinVersion=10.0.19041
OutputDir=..\.build
OutputBaseFilename=Setup
Compression=lzma2/fast
SolidCompression=yes
UninstallDisplayIcon={app}\TNGHOffline.exe
CloseApplications=no

[Files]
Source: "..\.build\stage\dist\TNGHOffline\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\TNGH Offline"; Filename: "{app}\TNGHOffline.exe"
Name: "{userdesktop}\TNGH Offline"; Filename: "{app}\TNGHOffline.exe"
