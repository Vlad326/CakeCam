# CakeCam Setup

Build on Windows x64 with Inno Setup 7 and the .NET Framework 4.x C# compiler.
Run from the repository root in PowerShell.

```powershell
.\installer\build.ps1
```

The output is `dist\CakeCam-Setup.exe`. The launcher in `build\installer`
requires the installed runtime and is not a standalone application.

Setup uses parts of [7-Zip](https://www.7-zip.org/) by Igor Pavlov under
GNU LGPL v2.1 or later. See the [is7z source](https://github.com/jrsoftware/is7z/tree/42d4dfc68fc845be12d2ae4fdbe3429db5e580a7),
[license and exceptions](is7z-LICENSE.txt) and [distribution notes](../THIRD_PARTY_NOTICES.md).

## Test both editions

1. Run Setup as a regular user. Choose **CPU Only** and a new, writable folder.
2. Let Setup download Python 3.11.9, pip and dependencies. Allow about 3 GB
   of free space for staging and installation on the same drive.
3. Start CakeCam from the shortcut. Check the CPU Only window title, open
   an ONNX model and test a video, recording and OBS switching.
4. Close CakeCam and uninstall it through Windows Settings. Check that your
   recordings and settings remain in the installation folder.
5. Run Setup again and choose **Full**. Allow about 20 GB of free space during
   installation. Test ONNX and a trusted PyTorch model. Check the GPU status
   with a compatible NVIDIA driver. Setup does not install GPU drivers.

The two editions share one Windows uninstall entry. Uninstall the existing
edition before switching. The private Python runtime stays inside the app
folder. The installer does not change PATH or install packages into a system
Python environment. Models are supplied separately.

Setup reports download or dependency errors before copying the application.
For a persistent installer log, run `.\dist\CakeCam-Setup.exe /LOG="CakeCam-Setup.log"`.
If the launcher reports a Python error, check `startup.log` in the app folder.
