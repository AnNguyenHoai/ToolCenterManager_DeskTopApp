; Installer of CenterManager Online, the app for client computers of the server.
; Compiled by build_release.py --server, which passes AppVersion, NumericVersion,
; PackageDir and IconFile.

#define AppName "CenterManager Online"

[Setup]
; Never change AppId: an update finds the installed version by it.
AppId={{2ADBEEF8-4A77-4FC9-B6DA-7C9F93104138}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=AN TECHKIDS
AppPublisherURL=https://github.com/AnNguyenHoai/ToolCenterManager_DeskTopApp/releases
VersionInfoVersion={#NumericVersion}
; For one Windows user, without administrator rights.
PrivilegesRequired=lowest
DefaultDirName={autopf}\{#AppName}
DisableDirPage=yes
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
; SERVER_EDITION_MUTEX in core/application_identity.py. The app must be closed by its
; user, who may have unsaved input, so Setup never closes it.
AppMutex=AnTechKids.CenterManager.Online.Running
CloseApplications=no
SetupMutex=AnTechKids.CenterManager.Online.Setup
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\CenterManager.exe
WizardStyle=modern
Compression=lzma2
SolidCompression=yes

[Files]
Source: "{#PackageDir}\*"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\CenterManager.exe"; WorkingDir: "{userdocs}"; AppUserModelID: "AnTechKids.CenterManager.Online"
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\CenterManager.exe"; WorkingDir: "{userdocs}"; AppUserModelID: "AnTechKids.CenterManager.Online"

[Run]
Filename: "{app}\CenterManager.exe"; WorkingDir: "{userdocs}"; Description: "Mở {#AppName}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; What the app writes there: the server address, logs and empty folders.
Type: filesandordirs; Name: "{app}\runtime"
Type: files; Name: "{app}\error.log"

[Messages]
SetupAppTitle=Cài đặt
SetupWindowTitle=Cài đặt %1
UninstallAppTitle=Gỡ cài đặt
UninstallAppFullTitle=Gỡ cài đặt %1
ConfirmTitle=Xác nhận
ErrorTitle=Lỗi
SetupAppRunningError=%1 đang mở.%n%nHãy lưu việc đang làm và đóng app, rồi bấm OK để tiếp tục, hoặc Cancel để thoát.
UninstallAppRunningError=%1 đang mở.%n%nHãy lưu việc đang làm và đóng app, rồi bấm OK để tiếp tục, hoặc Cancel để thoát.
ExitSetupTitle=Thoát cài đặt
ExitSetupMessage=Chưa cài xong. Nếu thoát bây giờ, app sẽ chưa được cài.%n%nBạn có muốn thoát không?
ButtonBack=< &Quay lại
ButtonNext=&Tiếp >
ButtonInstall=&Cài đặt
ButtonCancel=Hủy
ButtonFinish=&Xong
ClickNext=Bấm Tiếp để tiếp tục, hoặc Hủy để thoát.
WizardReady=Sẵn sàng cài đặt
ReadyLabel1=Đã sẵn sàng cài [name] vào máy này.
ReadyLabel2a=Bấm Cài đặt để bắt đầu. Địa chỉ máy chủ đã nhập ở bản trước được giữ nguyên.
ReadyLabel2b=Bấm Cài đặt để bắt đầu. Địa chỉ máy chủ đã nhập ở bản trước được giữ nguyên.
WizardPreparing=Đang chuẩn bị cài đặt
PreparingDesc=Đang chuẩn bị cài [name] vào máy này.
CannotContinue=Không thể tiếp tục cài đặt. Bấm Hủy để thoát.
WizardInstalling=Đang cài đặt
InstallingLabel=Vui lòng chờ trong khi [name] được cài vào máy này.
StatusExtractFiles=Đang chép file...
StatusCreateIcons=Đang tạo lối tắt...
StatusSavingUninstall=Đang lưu thông tin gỡ cài đặt...
StatusRunProgram=Đang hoàn tất...
FinishedHeadingLabel=Đã cài xong [name]
FinishedLabelNoIcons=[name] đã được cài vào máy này.
FinishedLabel=[name] đã được cài vào máy này. Mở app bằng lối tắt trên màn hình Desktop hoặc trong Start Menu.
ClickFinish=Bấm Xong để đóng cửa sổ này.
ConfirmUninstall=Gỡ %1 khỏi máy này? Địa chỉ máy chủ đã lưu cũng bị xóa. Dữ liệu trên máy chủ không bị ảnh hưởng.
StatusUninstalling=Đang gỡ %1...
WizardUninstalling=Đang gỡ cài đặt
UninstallStatusLabel=Vui lòng chờ trong khi %1 được gỡ khỏi máy này.
UninstalledAll=Đã gỡ %1 khỏi máy này.
UninstalledMost=Đã gỡ %1. Còn vài file chưa xóa được, bạn có thể tự xóa.

[Code]
{ Uninstalling deletes the runtime folder, which holds the data of the older app.
  The folder is never asked for, but /DIR on the command line can still name one. }
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if DirExists(ExpandConstant('{app}\git')) or DirExists(ExpandConstant('{app}\AdminTools'))
    or FileExists(ExpandConstant('{app}\alembic.ini')) then
    Result := 'Thư mục này chứa app CenterManager cũ. Hãy cài vào thư mục khác.';
end;
