<!--
Copyright 2026 Vlad Kolmogorov
SPDX-License-Identifier: Apache-2.0
-->

<p align="center">
  <img width="80%" alt="CakeCam" src="docs/banner-dark.png#gh-dark-mode-only" />
  <img width="80%" alt="CakeCam" src="docs/banner-light.png#gh-light-mode-only" />
</p>

<p align="center">
  <strong>English</strong> · <a href="README_RU.md" lang="ru">Русский</a>
</p>

CakeCam uses YOLO to track robots from above and switches OBS to the camera
covering the action.

https://github.com/user-attachments/assets/b46b1420-c0c1-4d22-a46c-9506af353f02

## How it works

- **Input** comes from an overhead camera or a video file.
- **YOLO** detects robots inside the arena. The preview stays full-frame.
- **Trigger zones** count robots and tell OBS which camera to show.
  Hold timers prevent rapid cuts.
- **Recording** saves clean, full-frame MKV video and per-frame detections
  in a matching `.jsonl` file.

**Stack** — Python 3.11, imgui-bundle, OpenCV, Ultralytics, OpenVINO,
PyAV (FFmpeg), OBS WebSocket v5.

[Architecture](ARCHITECTURE.md)

## Download

Run [CakeCam-Setup.exe](https://github.com/Vlad326/CakeCam/releases)
on **Windows 10 or 11 (x64)**. Setup downloads Python and dependencies.

- **CPU Only** (≈ 0.5 GB installed) runs `.onnx` models on the CPU with OpenVINO.

- **Full** (≈ 6.5 GB installed) adds `.pt` models with PyTorch.
  GPU acceleration requires an NVIDIA card and a driver supporting CUDA 12.8.

During setup, allow 3 GB of free space for CPU Only or 20 GB for Full.

Robot detection models are not included. To switch editions, uninstall the
current one first.

## First run

1. Choose a DirectShow camera under **Main Camera** and click **Apply**,
   or open a video file.

2. Select your model under **YOLO**.

3. Enable **Edit on video** and draw the arena. Press **Enter** to close
   the outline and **N** to start a zone. Assign each zone a camera ID.

4. In OBS, create a scene for each camera, including the overhead one.
   Name them `AICam_<camera id>`, for example `AICam_0` and `AICam_1`.

5. Enable **Tools → WebSocket Server Settings** in OBS, enter the connection
   details in CakeCam and turn on **Auto switch**.

> [!TIP]
> To test OBS switching with camera IDs 0, 1 and 2, skip step 4 and import
> [CakeCam.json](docs/CakeCam.json) via **Scene Collection → Import**.
> Select **CakeCam Demo** before enabling **Auto switch**.

> [!WARNING]
> Keep `config.ini` private. CakeCam saves the OBS password in plain text.

## Run from source

Clone the repository in PowerShell on Windows.

```powershell
git clone https://github.com/Vlad326/CakeCam.git
cd CakeCam
```

Create a Python 3.11 x64 environment, install dependencies and run CakeCam.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install -r requirements-yolo.txt
python main.py
```

For CPU Only, replace the second `pip` command with
`pip install openvino==2026.5.0`. For playback and recording alone, skip that command.

<details>
<summary>Tests and Windows builds</summary>

```powershell
pip install -r requirements-dev.txt
python -m pytest -q
```

From the Full environment, choose a build command after installing PyInstaller.

```powershell
pip install pyinstaller
pyinstaller CakeCam.spec --noconfirm                # Full
pyinstaller CakeCam.spec --noconfirm -- --cpu-only  # CPU Only
```

Keep `CakeCam.exe` and `_internal/` together. PyAV includes the FFmpeg DLLs.
No separate `ffmpeg.exe` is needed.

[Installer guide](installer/README.md) · [Distribution notes](THIRD_PARTY_NOTICES.md)

</details>

## Crashilovo

CakeCam was built for Crashilovo, a robot combat competition in Pushkin, Russia.
It ran for **about 7 hours without interruption** during the live broadcast.

[Website](https://crashilovo.ru/) · [VK](https://vk.com/bro_robotics) · [Telegram](https://t.me/bro_robotics)

## License

CakeCam source code is licensed under [Apache 2.0](LICENSE).
The CPU Only application uses [GPL v3](licenses/GPL-3.0.txt) and Full uses
[AGPL v3](licenses/AGPL-3.0.txt).

[Third-party notices](THIRD_PARTY_NOTICES.md)

© 2026 Vlad Kolmogorov ([Vlad326](https://github.com/Vlad326)).
