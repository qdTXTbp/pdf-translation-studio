#define Product "PDF 翻译工作台"
#define Bin "PDFTranslationStudio.exe"
[Setup]
AppId={{24AFCE19-5B84-4F6D-93B5-43DDE75BD45A}
AppName={#Product}
AppVersion=2.1.0-rc.1
Uninstallable=not Staging
CreateUninstallRegKey=not Staging
AppPublisher=PDF Translation Studio
VersionInfoVersion=2.1.0.1
AppPublisherURL=https://github.com/qdTXTbp/pdf-translation-studio
DefaultDirName={localappdata}\Programs\PDFTranslationStudio
DefaultGroupName={#Product}
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=
MinVersion=10.0
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
DisableDirPage=no
UninstallDisplayIcon={app}\{#Bin}
OutputDir=..\release
OutputBaseFilename=PDFTranslationStudio-2.1.0-rc.1-win-x64-setup
SetupIconFile=..\studio\assets\book.ico
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
UsePreviousTasks=yes
CloseApplications=no
RestartApplications=no
ChangesAssociations=no

[Languages]
Name: "zh"; MessagesFile: "compiler:Default.isl"

[Messages]
SetupAppTitle=安装程序
SetupWindowTitle=安装 %1
UninstallAppTitle=卸载
UninstallAppFullTitle=卸载 %1
WelcomeLabel1=欢迎安装 [name]
ButtonBack=< 上一步(&B)
ButtonNext=下一步(&N) >
ButtonInstall=安装(&I)
ButtonOK=确定
ButtonCancel=取消
ButtonYes=是(&Y)
ButtonNo=否(&N)
ButtonFinish=完成(&F)
ButtonBrowse=浏览(&B)…
ButtonWizardBrowse=浏览(&R)…
ButtonNewFolder=新建文件夹
ClickNext=单击“下一步”继续。
WizardSelectDir=选择安装目录
SelectDirDesc=将 [name] 安装到哪里？
SelectDirLabel3=程序将安装到以下文件夹。
SelectDirBrowseLabel=单击“下一步”继续，或单击“浏览”选择其他文件夹。
DiskSpaceMBLabel=需要至少 [mb] MB 可用空间。翻译模型可在应用内另行选装。
DiskSpaceGBLabel=需要至少 [gb] GB 可用空间。翻译模型可在应用内另行选装。
WizardSelectTasks=选择快捷方式
SelectTasksDesc=启动工作台的方式
SelectTasksLabel2=选择要创建的快捷方式，单击“下一步”继续。
WizardReady=准备安装
ReadyLabel1=已准备好安装 [name]。
ReadyLabel2a=单击“安装”继续，或返回修改设置。
ReadyMemoDir=安装目录
ReadyMemoTasks=快捷方式
WizardPreparing=准备安装
WizardInstalling=正在安装
InstallingLabel=正在安装 [name]，请稍候。
FinishedHeadingLabel=[name] 已安装
FinishedLabel=可从开始菜单或桌面快捷方式打开。首次使用请在引擎中心选择本地语言包、模型或在线服务。
FinishedLabelNoIcons=[name] 已安装完成。
StatusCreateDirs=正在创建目录…
StatusExtractFiles=正在复制组件…
StatusCreateIcons=正在创建快捷方式…
StatusSavingUninstall=正在保存卸载信息…
StatusRunProgram=即将完成…
StatusRollback=正在还原…
ConfirmUninstall=确认卸载 %1？%n%n任务、PDF、术语库、引擎资源和系统凭据会保留在当前账号下。
UninstalledAll=%1 已卸载，工作数据已保留。
StatusUninstalling=正在卸载 %1…

[Code]
function Staging: Boolean;
begin
  Result := ExpandConstant('{param:PTSSTAGE|0}') = '1';
end;

[Tasks]
Name: "desktopicon"; Description: "在桌面创建快捷方式"; GroupDescription: "工作台图标"
[Files]
Source: "..\dist\PDFTranslationStudio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Icons]
Name: "{userprograms}\{#Product}"; Check: not Staging; Filename: "{app}\{#Bin}"; WorkingDir: "{app}"; AppUserModelID: "PDFTranslationStudio.Desktop.2"
Name: "{userdesktop}\{#Product}"; Filename: "{app}\{#Bin}"; WorkingDir: "{app}"; Tasks: desktopicon; Check: not Staging; AppUserModelID: "PDFTranslationStudio.Desktop.2"
[Run]
Filename: "{app}\{#Bin}"; Description: "启动 PDF 翻译工作台"; Flags: nowait postinstall skipifsilent
