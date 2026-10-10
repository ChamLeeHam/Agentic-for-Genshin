; Build with scripts/build-user-installer.ps1. Never stage from an installed user's data folder.
#ifndef PayloadDir
  #error PayloadDir is required
#endif
#ifndef ReleaseVersion
  #error ReleaseVersion is required
#endif
#ifndef ArtifactDir
  #error ArtifactDir is required
#endif

[Setup]
AppId={{7DCB8DA9-7A5F-4B8D-9D5A-4D531EF55ECB}
AppName=原神小助手（用户版）
AppVersion={#ReleaseVersion}
AppPublisher=Ricardo.CHEN
DefaultDirName={code:DefaultInstallDirectory}
DefaultGroupName=原神小助手（用户版）
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0.17763
WizardStyle=modern
DisableProgramGroupPage=yes
AllowNoIcons=yes
CloseApplications=no
RestartApplications=no
OutputDir={#ArtifactDir}
OutputBaseFilename=原神小助手_用户安装包_{#ReleaseVersion}_x64
SetupIconFile={#PayloadDir}\Assets\app.ico
UninstallDisplayIcon={app}\原神小助手.exe
Compression=lzma2/normal
SolidCompression=yes
DiskSpanning=no
VersionInfoVersion={#ReleaseVersion}
InfoBeforeFile={#PayloadDir}\使用说明.md

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "快捷方式："

[Files]
Source: "{#PayloadDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\原神小助手（用户版）\原神小助手（用户版）"; Filename: "{app}\原神小助手.exe"; WorkingDir: "{app}"; Flags: createonlyiffileexists
Name: "{userprograms}\原神小助手（用户版）\使用说明"; Filename: "{app}\使用说明.md"; WorkingDir: "{app}"; Flags: createonlyiffileexists
Name: "{userdesktop}\原神小助手（用户版）"; Filename: "{app}\原神小助手.exe"; WorkingDir: "{app}"; Tasks: desktopicon; Flags: createonlyiffileexists

[Run]
Filename: "{app}\原神小助手.exe"; Description: "打开原神小助手"; WorkingDir: "{app}"; Flags: nowait postinstall skipifsilent

[Code]
function DefaultInstallDirectory(Param: String): String;
begin
  if DirExists('D:\') then
    Result := 'D:\Apps\原神小助手用户版'
  else
    Result := ExpandConstant('{localappdata}\Programs\原神小助手用户版');
end;
