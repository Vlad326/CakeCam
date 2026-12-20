; Copyright 2026 Vlad Kolmogorov
; SPDX-License-Identifier: Apache-2.0
#define Torch "torch-2.7.0+cu128-cp311-cp311-win_amd64.whl"
#define Vision "torchvision-0.22.0+cu128-cp311-cp311-win_amd64.whl"

[Setup]
AppId=CakeCam.Desktop
AppName=CakeCam
AppVersion=1.0.0
VersionInfoVersion=1.0.0.0
VersionInfoCopyright=© 2026 Vlad Kolmogorov
DefaultDirName={localappdata}\Programs\CakeCam
DefaultGroupName=CakeCam
DisableProgramGroupPage=yes
DisableDirPage=no
DisableWelcomePage=no
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0
OutputDir=..\dist
OutputBaseFilename=CakeCam-Setup
Compression=lzma2
SolidCompression=yes
ArchiveExtraction=full
SetupIconFile=..\assets\CakeCam.ico
UninstallDisplayIcon={app}\CakeCam.exe
WizardStyle=modern dark polar
WizardBackColor=#101B2C
WizardSmallImageFile=..\assets\app_settings\icon.png
WizardSmallImageBackColor=#101B2C
WizardImageFile=
SetupLogging=yes
ShowLanguageDialog=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: desktopicon; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\docs\banner-dark.png"; Flags: dontcopy
Source: "..\build\installer\cpu.png"; Flags: dontcopy
Source: "..\build\installer\cpu-selected.png"; Flags: dontcopy
Source: "..\build\installer\full.png"; Flags: dontcopy
Source: "..\build\installer\full-selected.png"; Flags: dontcopy
Source: "..\requirements.txt"; Flags: dontcopy
Source: "..\build\installer\CakeCam.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "start.pyw"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\main.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\cakecam\*.py"; DestDir: "{app}\cakecam"; Flags: ignoreversion
Source: "..\assets\CakeCam.ico"; DestDir: "{app}\assets"; Flags: ignoreversion
Source: "..\assets\CakeCam-Start.ico"; DestDir: "{app}\assets"; Flags: ignoreversion
Source: "..\assets\app_settings\icon.png"; DestDir: "{app}\assets\app_settings"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}\licenses"; DestName: "Apache-2.0.txt"; Flags: ignoreversion
Source: "..\licenses\GPL-3.0.txt"; DestDir: "{app}\licenses"; Flags: ignoreversion
Source: "..\licenses\AGPL-3.0.txt"; DestDir: "{app}\licenses"; Check: IsFull; Flags: ignoreversion
Source: "..\licenses\third-party\*"; DestDir: "{app}\licenses\third-party"; Flags: ignoreversion
Source: "is7z-LICENSE.txt"; DestDir: "{app}\licenses\third-party"; Flags: ignoreversion
Source: "..\THIRD_PARTY_NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\licenses\GPL-3.0.txt"; DestDir: "{app}"; DestName: "LICENSE"; Check: not IsFull; Flags: ignoreversion
Source: "..\licenses\AGPL-3.0.txt"; DestDir: "{app}"; DestName: "LICENSE"; Check: IsFull; Flags: ignoreversion
Source: "{tmp}\runtime\*"; DestDir: "{app}\runtime"; Flags: external recursesubdirs createallsubdirs ignoreversion; ExternalSize: 1000000000

[Icons]
Name: "{group}\CakeCam"; Filename: "{app}\CakeCam.exe"; WorkingDir: "{app}"; IconFilename: "{app}\assets\CakeCam-Start.ico"; AppUserModelID: "{code:ModelID}"
Name: "{autodesktop}\CakeCam"; Filename: "{app}\CakeCam.exe"; WorkingDir: "{app}"; Tasks: desktopicon; AppUserModelID: "{code:ModelID}"

[Run]
Filename: "{app}\CakeCam.exe"; Description: "Launch CakeCam"; WorkingDir: "{app}"; Flags: postinstall nowait skipifsilent unchecked

[Code]
var
  FullSelected: Boolean;
  CPU, Full: TBitmapButton;
  Banner: TBitmapImage;
  Summary, Info: TNewStaticText;
  Downloads: TDownloadWizardPage;
  Packages: TOutputProgressWizardPage;
  TransferPanel: TPanel;
  TransferText: TNewStaticText;
  CurrentFile: String;
  Started, LastUpdate: Int64;
  Step: String;
  Attempt: Integer;

function TickCount: Int64;
  external 'GetTickCount64@kernel32.dll stdcall';

function GetWindowLong(Wnd: HWND; Index: Integer): Integer;
  external 'GetWindowLongW@user32.dll stdcall';
function SetWindowLong(Wnd: HWND; Index, Value: Integer): Integer;
  external 'SetWindowLongW@user32.dll stdcall';

function SizeText(Bytes: Int64): String;
begin
  if Bytes >= 1000000000 then Result := Format('%.2f GB', [Bytes / 1000000000.0])
  else Result := Format('%.1f MB', [Bytes / 1000000.0]);
end;

function Transfer(const Url, FileName: String; const Progress, ProgressMax: Int64): Boolean;
var
  Elapsed, NowMs, Rate, Seconds: Int64;
  S: String;
begin
  Result := not Downloads.AbortedByUser;
  if not Result then Exit;
  NowMs := TickCount;
  if FileName <> CurrentFile then begin
    CurrentFile := FileName;
    Started := NowMs;
    LastUpdate := 0;
  end;
  if (NowMs - LastUpdate < 500) and (Progress <> ProgressMax) then Exit;
  LastUpdate := NowMs;
  Elapsed := NowMs - Started;
  S := SizeText(Progress);
  if ProgressMax > 0 then begin
    S := S + ' / ' + SizeText(ProgressMax);
  end;
  if (Elapsed >= 1000) and (Progress > 0) then begin
    Rate := Progress * 1000 div Elapsed;
    S := S + '     ' + SizeText(Rate) + '/s';
    if (Rate > 0) and (ProgressMax > Progress) then begin
      Seconds := (ProgressMax - Progress + Rate - 1) div Rate;
      S := S + '     ';
      if Seconds >= 3600 then
        S := S + IntToStr(Seconds div 3600) + ' h ';
      S := S + IntToStr((Seconds div 60) mod 60) + ' min ' +
        IntToStr(Seconds mod 60) + ' sec left for this file';
    end;
  end;
  if TransferText.Caption <> S then TransferText.Caption := S;
end;

function IsFull: Boolean;
begin
  Result := FullSelected;
end;

function ModelID(Param: String): String;
begin
  if IsFull then Result := 'CakeCam.Desktop.Full'
  else Result := 'CakeCam.Desktop.CPU';
end;

procedure ChooseEdition(Sender: TObject);
begin
  FullSelected := Sender = Full;
  if FullSelected then begin
    CPU.PngImage.LoadFromFile(ExpandConstant('{tmp}\cpu.png'));
    Full.PngImage.LoadFromFile(ExpandConstant('{tmp}\full-selected.png'));
    Summary.Caption := 'NVIDIA GPU acceleration adds several GB to the download.';
    Info.Caption := 'Internet required   /   Models not included   /   AGPL v3';
  end else begin
    CPU.PngImage.LoadFromFile(ExpandConstant('{tmp}\cpu-selected.png'));
    Full.PngImage.LoadFromFile(ExpandConstant('{tmp}\full.png'));
    Summary.Caption := 'Smaller download without PyTorch or CUDA.';
    Info.Caption := 'Internet required   /   Models not included   /   GPL v3';
  end;
end;

function Choice(const Title: String): TBitmapButton;
begin
  Result := TBitmapButton.Create(WizardForm);
  Result.Parent := WizardForm.WelcomePage;
  Result.BackColor := clNone;
  Result.Stretch := True;
  Result.Cursor := crHand;
  Result.TabStop := True;
  Result.Caption := Title;
  Result.OnClick := @ChooseEdition;
end;

function CenteredText: TNewStaticText;
begin
  Result := TNewStaticText.Create(WizardForm);
  Result.Parent := WizardForm.WelcomePage;
  Result.AutoSize := False;
  Result.Alignment := taCenter;
end;

function GetDpiForWindow(Window: HWND): Cardinal;
  external 'GetDpiForWindow@user32.dll stdcall delayload';

function RecommendedGB: Integer;
begin
  if IsFull then Result := 20 else Result := 3;
end;

procedure CurPageChanged(CurPageID: Integer);
var
  W, H, LogoW, Margin, CardW, CardH, Y, LineHeight: Integer;
  DPI: Integer;
begin
  { Apply the size after Setup has scaled the wizard and its controls. }
  try
    DPI := GetDpiForWindow(WizardForm.Handle);
  except
    DPI := 96;
  end;
  WizardForm.ClientHeight := (408 * DPI + 48) div 96;
  if (CurPageID = wpFinished) and WizardForm.RunList.Visible then begin
    WizardForm.WizardBitmapImage2.Visible := False;
    W := WizardForm.FinishedPage.ClientWidth;
    Margin := W * 7 div 100;
    W := W - 2 * Margin;
    Y := WizardForm.NextButton.Height;
    with WizardForm.FinishedHeadingLabel do begin
      Caption := 'CakeCam installed successfully';
      SetBounds(Margin, Y, W, Height);
      AdjustHeight;
      Y := Top + Height + ScaleY(14);
    end;
    with WizardForm.FinishedLabel do begin
      Caption := 'CakeCam is ready to use.';
      SetBounds(Margin, Y, W, Height);
      AdjustHeight;
      Y := Top + Height + ScaleY(14);
    end;
    { Offset the checklist's internal padding so the box lines up with the text. }
    WizardForm.RunList.SetBounds(Margin - ScaleX(4), Y, W + ScaleX(4),
      WizardForm.FinishedPage.ClientHeight - Y);
    WizardForm.NextButton.Left := WizardForm.CancelButton.Left +
      WizardForm.CancelButton.Width - WizardForm.NextButton.Width;
    Exit;
  end;
  if CurPageID = wpSelectDir then begin
    WizardForm.DiskSpaceLabel.Caption := Format('Recommended free space during setup: %d GB', [RecommendedGB]);
    WizardForm.SelectDirBrowseLabel.Visible := False;
    WizardForm.DirEdit.Top := WizardForm.SelectDirBrowseLabel.Top;
    WizardForm.DirBrowseButton.Top := WizardForm.DirEdit.Top +
      (WizardForm.DirEdit.Height - WizardForm.DirBrowseButton.Height) div 2;
    Exit;
  end;
  if CurPageID <> wpWelcome then Exit;
  WizardForm.WelcomeLabel1.Visible := False;
  WizardForm.WelcomeLabel2.Visible := False;
  WizardForm.WizardBitmapImage.Visible := False;
  W := WizardForm.WelcomePage.ClientWidth;
  H := WizardForm.WelcomePage.ClientHeight;
  LogoW := W * 2 div 3;
  Banner.SetBounds((W - LogoW) div 2, H * 6 div 100, LogoW, LogoW * 2 div 9);
  Margin := W * 13 div 100;
  CardW := (W - 2 * Margin - W div 32) div 2;
  CardH := (CardW - 4) * 150 div 276 + 4;
  Y := H * 39 div 100;
  CPU.SetBounds(Margin, Y, CardW, CardH);
  Full.SetBounds(W - Margin - CardW, Y, CardW, CardH);
  LineHeight := (21 * DPI + 48) div 96;
  Y := H - 2 * LineHeight - (5 * DPI + 48) div 96;
  Summary.SetBounds(0, Y, W, LineHeight);
  Info.SetBounds(0, Y + LineHeight, W, LineHeight);
end;

procedure InitializeWizard;
begin
  ExtractTemporaryFile('banner-dark.png');
  ExtractTemporaryFile('cpu.png');
  ExtractTemporaryFile('cpu-selected.png');
  ExtractTemporaryFile('full.png');
  ExtractTemporaryFile('full-selected.png');
  Banner := TBitmapImage.Create(WizardForm);
  Banner.Parent := WizardForm.WelcomePage;
  Banner.BackColor := clNone;
  Banner.Stretch := True;
  Banner.PngImage.LoadFromFile(ExpandConstant('{tmp}\banner-dark.png'));
  CPU := Choice('CPU Only, ONNX with OpenVINO');
  Full := Choice('Full, ONNX and PyTorch with CUDA');
  Summary := CenteredText;
  Info := CenteredText;
  Info.Font.Color := $D4BBA6;
  if CompareText(ExpandConstant('{param:EDITION|CPU}'), 'Full') = 0 then
    ChooseEdition(Full)
  else
    ChooseEdition(CPU);
  Downloads := CreateDownloadPage('Downloading CakeCam components',
    'Setup verifies each download before installation.', @Transfer);
  Downloads.ShowBaseNameInsteadOfUrl := True;
  TransferPanel := TPanel.Create(Downloads);
  TransferPanel.Parent := Downloads.Surface;
  TransferPanel.BevelOuter := bvNone;
  TransferPanel.Caption := '';
  TransferText := TNewStaticText.Create(Downloads);
  TransferText.Parent := TransferPanel;
  TransferText.AutoSize := False;
  TransferText.Align := alClient;
  TransferText.Color := Downloads.Msg2Label.Color;
  Packages := CreateOutputProgressPage('Preparing CakeCam',
    'Installing packages in an isolated Python environment.');
end;

function UpdateReadyMemo(Space, NewLine, UserInfo, DirInfo, TypeInfo, ComponentsInfo,
  GroupInfo, TasksInfo: String): String;
begin
  if IsFull then Result := 'CakeCam Full   /   PyTorch + OpenVINO'
  else Result := 'CakeCam CPU Only   /   OpenVINO';
  Result := Result + NewLine + NewLine + DirInfo + NewLine + NewLine + TasksInfo;
end;

function Fetch: Boolean;
begin
  Result := False;
  Downloads.Clear;
  Downloads.Add('https://www.python.org/ftp/python/3.11.9/python-3.11.9-embed-amd64.zip',
    'python.zip', '009d6bf7e3b2ddca3d784fa09f90fe54336d5b60f0e0f305c37f400bf83cfd3b');
  Downloads.Add('https://files.pythonhosted.org/packages/44/3c/d717024885424591d5376220b5e836c2d5293ce2011523c9de23ff7bf068/pip-25.3-py3-none-any.whl',
    'pip.zip', '9655943313a94722b7774661c21049070f6bbb0a1516bf02f7c8d5d9201514cd');
  if IsFull then begin
    Downloads.Add('https://download-r2.pytorch.org/whl/cu128/torch-2.7.0%2Bcu128-cp311-cp311-win_amd64.whl',
      '{#Torch}', 'bf88f647d76d79da9556ca55df49e45aff1d66c12797886364343179dd09a36c');
    Downloads.Add('https://download-r2.pytorch.org/whl/cu128/torchvision-0.22.0%2Bcu128-cp311-cp311-win_amd64.whl',
      '{#Vision}', 'f5dae1307c34813425c0b753530c035e1cc72af0bded395d1ba64dcb2872889f');
  end;
  CurrentFile := '';
  TransferText.Caption := '';
  Downloads.Show;
  try
    TransferPanel.SetBounds(Downloads.ProgressBar.Left,
      Downloads.ProgressBar.Top + Downloads.ProgressBar.Height + ScaleY(10),
      Downloads.ProgressBar.Width, WizardForm.CancelButton.Height);
    { WS_EX_COMPOSITED buffers just the changing download statistics. }
    SetWindowLong(TransferPanel.Handle, -20,
      GetWindowLong(TransferPanel.Handle, -20) or $02000000);
    with Downloads.AbortButton do begin
      Parent := WizardForm.CancelButton.Parent;
      Caption := 'Cancel';
      SetBounds(WizardForm.CancelButton.Left, WizardForm.CancelButton.Top,
        WizardForm.CancelButton.Width, WizardForm.CancelButton.Height);
      Visible := True;
      BringToFront;
    end;
    try
      Downloads.Download;
      Result := not Downloads.AbortedByUser;
    except
      if not Downloads.AbortedByUser then
        SuppressibleMsgBox(GetExceptionMessage, mbError, MB_OK, IDOK);
    end;
  finally
    Downloads.AbortButton.Parent := Downloads.Surface;
    Downloads.Hide;
  end;
end;

procedure PackageOutput(const S: String; const Error, FirstLine: Boolean);
begin
  Log(S);
  if (Trim(S) <> '') and not Error then Packages.SetText(Step, Copy(S, 1, 86));
end;

procedure RunPython(const Stage, Params: String);
var
  ExitCode: Integer;
begin
  if not ExecAndLogOutput(Stage + '\python.exe', '-B -u ' + Params, ExpandConstant('{tmp}'),
      SW_HIDE, ewWaitUntilTerminated, ExitCode, @PackageOutput) then
    RaiseException('Unable to start the private Python runtime.');
  if ExitCode <> 0 then
    RaiseException(Step + ' failed. Check the setup log for details.');
end;

procedure PrepareRuntime;
var
  Stage, Temp, Site, Args, CheckImports: String;
begin
  Temp := ExpandConstant('{tmp}');
  Attempt := Attempt + 1;
  Stage := Temp + '\stage-' + IntToStr(Attempt);
  Site := Stage + '\Lib\site-packages';
  Packages.Show;
  try
    Packages.SetText('Preparing Python 3.11.9', 'Your system Python will not be changed.');
    Packages.SetProgress(1, 10);
    ForceDirectories(Site);
    ExtractArchive(Temp + '\python.zip', Stage, '', True, nil);
    ExtractArchive(Temp + '\pip.zip', Site, '', True, nil);
    if not SaveStringToFile(Stage + '\python311._pth',
        'python311.zip'#13#10'.'#13#10'Lib\site-packages'#13#10'..'#13#10'import site'#13#10, False) then
      RaiseException('Could not configure Python.');
    if not FileExists(Temp + '\requirements.txt') then ExtractTemporaryFile('requirements.txt');
    Args := '-m pip --isolated --disable-pip-version-check install --no-compile --no-cache-dir ' +
      '--progress-bar off --no-warn-script-location --only-binary=:all: --index-url https://pypi.org/simple -r requirements.txt ';
    CheckImports := 'import cv2, av, numpy, openvino; from imgui_bundle import imgui, hello_imgui, immvision';
    if IsFull then begin
      Args := Args + '"{#Torch}" "{#Vision}" ultralytics==8.4.127 openvino==2026.5.0';
      CheckImports := 'import torch, torchvision, ultralytics; ' + CheckImports;
    end else begin
      Args := Args + 'openvino==2026.5.0';
      if not SaveStringToFile(Stage + '\cpu-only', 'CPU Only', False) then
        RaiseException('Could not save the selected edition.');
    end;
    Step := 'Installing dependencies';
    Packages.SetText(Step, 'This may take several minutes.');
    Packages.SetProgress(3, 10);
    RunPython(Stage, Args);
    Step := 'Checking installed packages';
    Packages.SetText(Step, 'Verifying package versions and imports.');
    Packages.SetProgress(9, 10);
    RunPython(Stage, '-m pip --isolated --disable-pip-version-check check');
    RunPython(Stage, '-c "' + CheckImports + '"');
    if not RenameFile(Stage, Temp + '\runtime') then
      RaiseException('Could not finalize the private runtime.');
    Packages.SetProgress(10, 10);
  finally
    Packages.Hide;
  end;
end;

function SpaceOK: Boolean;
var
  Temp, Dest: String;
  TempMB, DestMB: Integer;
  Available, Total: Int64;
begin
  Result := True;
  Temp := ExpandConstant('{tmp}');
  Dest := ExpandConstant('{app}');
  TempMB := RecommendedGB * 1000;
  if IsFull then DestMB := 7000 else DestMB := 1200;
  if CompareText(ExtractFileDrive(Temp), ExtractFileDrive(Dest)) <> 0 then
    TempMB := TempMB - DestMB;
  if GetSpaceOnDisk64(Temp, Available, Total) and (Available div 1000000 < TempMB) then
    Result := SuppressibleMsgBox(Format('Setup recommends %g GB free on %s for downloads and installation. Continue anyway?', [TempMB / 1000.0, ExtractFileDrive(Temp)]), mbConfirmation, MB_YESNO, IDNO) = IDYES
  else if GetSpaceOnDisk64(ExtractFileDrive(Dest) + '\', Available, Total) and (Available div 1000000 < DestMB) then
    Result := SuppressibleMsgBox(Format('Setup recommends %g GB free on the target drive. Continue anyway?', [DestMB / 1000.0]), mbConfirmation, MB_YESNO, IDNO) = IDYES;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if CurPageID <> wpReady then Exit;
  if DirExists(ExpandConstant('{app}\runtime')) or FileExists(ExpandConstant('{app}\main.py')) or
      FileExists(ExpandConstant('{app}\CakeCam.exe')) then begin
    SuppressibleMsgBox('Choose an empty folder or uninstall the previous version of CakeCam first.',
      mbError, MB_OK, IDOK);
    Result := False;
    Exit;
  end;
  Result := False;
  if not SpaceOK then Exit;
  try
    if not Fetch then Exit;
    PrepareRuntime;
    if not FileExists(ExpandConstant('{tmp}\runtime\python.exe')) then
      RaiseException('The Python runtime was not prepared.');
    Result := True;
  except
    Result := False;
    SuppressibleMsgBox(GetExceptionMessage + #13#10#13#10 + 'Setup log: ' +
      ExpandConstant('{log}'), mbError, MB_OK, IDOK);
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if not FileExists(ExpandConstant('{tmp}\runtime\python.exe')) then
    Result := 'The Python runtime is missing. Go back and retry the download.';
end;

