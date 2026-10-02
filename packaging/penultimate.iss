; Inno Setup script for the Windows installer: wraps the PyInstaller folder
; (dist\Penultimate) into Penultimate-Setup.exe. Built in CI, see build.yml:
;
;   ISCC /DAppVersion=0.18.0 /DSetupIcon=..\build\penultimate.ico packaging\penultimate.iss
;
; Per user, never per machine: no administrator prompt to install, and none
; when the app updates itself by running the next release's installer
; silently (src/updater.py, run_installer_after).

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
; Never change the AppId: it is how an installer recognises the copy it is
; upgrading, and a new one would install a second Penultimate beside the first.
AppId={{CF93962E-7416-4392-9D7F-AC941C8DE6BA}
AppName=Penultimate
AppVersion={#AppVersion}
AppPublisher=Mischou01
AppPublisherURL=https://github.com/Mischou01/penultimate
AppUpdatesURL=https://github.com/Mischou01/penultimate/releases
DefaultDirName={autopf}\Penultimate
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=Penultimate-Setup
#ifdef SetupIcon
SetupIconFile={#SetupIcon}
#endif
UninstallDisplayIcon={app}\Penultimate.exe
UninstallDisplayName=Penultimate
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; The previous version's libraries go first: a module the new build no longer
; ships would otherwise linger and could be imported in place of nothing.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\Penultimate\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Penultimate"; Filename: "{app}\Penultimate.exe"
Name: "{autodesktop}\Penultimate"; Filename: "{app}\Penultimate.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Penultimate.exe"; Description: "{cm:LaunchProgram,Penultimate}"; Flags: nowait postinstall skipifsilent
; An update started from inside the app asks to be reopened afterwards.
Filename: "{app}\Penultimate.exe"; Flags: nowait; Check: Relaunching

[Code]
const
  SYNCHRONIZE = $00100000;
  WAIT_LIMIT_MS = 60000;

var
  RemoveEverything: Boolean;

function OpenProcess(Access: DWORD; Inherit: BOOL; Pid: DWORD): THandle;
  external 'OpenProcess@kernel32.dll stdcall';
function WaitForSingleObject(Handle: THandle; Milliseconds: DWORD): DWORD;
  external 'WaitForSingleObject@kernel32.dll stdcall';
function CloseHandle(Handle: THandle): BOOL;
  external 'CloseHandle@kernel32.dll stdcall';

{ /waitpid=N: the app that started this update is saving and quitting, and its
  files are in use until it has. A process already gone opens as 0. }
function InitializeSetup(): Boolean;
var
  Pid: Integer;
  Handle: THandle;
begin
  Pid := StrToIntDef(ExpandConstant('{param:waitpid|0}'), 0);
  if Pid > 0 then
  begin
    Handle := OpenProcess(SYNCHRONIZE, False, Pid);
    if Handle <> 0 then
    begin
      WaitForSingleObject(Handle, WAIT_LIMIT_MS);
      CloseHandle(Handle);
    end;
  end;
  Result := True;
end;

{ Saved API keys always go; settings and models only when asked, since a
  reinstall would want them back. Notes are never touched. A silent uninstall
  keeps them: nobody was asked. }
function InitializeUninstall(): Boolean;
begin
  RemoveEverything := (not UninstallSilent) and (MsgBox(
    'Also remove your settings, the version history kept outside your ' +
    'notebooks, and the downloaded speech and handwriting models?' + #13#10#13#10 +
    'Your notes stay where they are either way.',
    mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES);
  Result := True;
end;

{ The app knows where it keeps things (src/core/app_files.py), so it does the
  removing, while it is still there to run. }
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Args: String;
  Code: Integer;
begin
  if CurUninstallStep <> usUninstall then
    Exit;
  Args := 'remove-data';
  if RemoveEverything then
    Args := Args + ' --settings --models';
  Exec(ExpandConstant('{app}\Penultimate.exe'), Args, '', SW_HIDE,
    ewWaitUntilTerminated, Code);
end;

function Relaunching(): Boolean;
begin
  Result := ExpandConstant('{param:relaunch|0}') = '1';
end;
