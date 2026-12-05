[Setup]
AppId={{B8381188-0384-458B-A3F2-DD86B68C22BB}
AppName=JMComic 阅读器
AppVersion={#ReaderVersion}
AppPublisher=Cookie-Zalea
DefaultDirName={localappdata}\Programs\JMComicReader
DefaultGroupName=JMComic 阅读器
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\assets\icon.ico
SetupIconFile={#PayloadDir}\assets\icon.ico
OutputBaseFilename=setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
DisableProgramGroupPage=yes

[Files]
Source: "{#PayloadDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; Flags: unchecked

[Icons]
Name: "{group}\JMComic 阅读器"; Filename: "{app}\runtime\pythonw.exe"; Parameters: """{app}\app.py"""; WorkingDir: "{app}"; IconFilename: "{app}\assets\icon.ico"
Name: "{userdesktop}\JMComic 阅读器"; Filename: "{app}\runtime\pythonw.exe"; Parameters: """{app}\app.py"""; WorkingDir: "{app}"; IconFilename: "{app}\assets\icon.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\runtime\pythonw.exe"; Parameters: """{app}\app.py"""; WorkingDir: "{app}"; Description: "启动 JMComic 阅读器"; Flags: postinstall nowait skipifsilent

