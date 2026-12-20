# CakeCam licensing and distribution

Copyright © 2026 Vlad Kolmogorov

| Component | Terms |
| --- | --- |
| Original CakeCam source, including build scripts | Apache License 2.0 |
| CPU Only application | GNU GPL version 3 (GPL-3.0-only) |
| Full application, including Ultralytics | GNU AGPL version 3 (AGPL-3.0-only) |

The Apache grant for CakeCam's original files remains available separately.
Third-party components retain their own copyright and license notices.
Neither build includes model weights. Check the terms of any model you add,
including models exported to ONNX.

## CakeCam Setup

`CakeCam-Setup.exe` uses [Inno Setup](https://jrsoftware.org/isinfo.php).
It contains the CakeCam launcher, Python source files, assets and notices.
During installation it downloads Python 3.11.9 from Python.org, pip and
packages from PyPI, and, for Full only, CUDA-enabled PyTorch and torchvision
wheels from PyTorch. These downloads form a private runtime on the user's PC.

To extract archives, Setup uses parts of [7-Zip](https://www.7-zip.org/),
copyright © 1999–2026 Igor Pavlov, through Inno Setup's
[is7z 26.02 source tree](https://github.com/jrsoftware/is7z/tree/42d4dfc68fc845be12d2ae4fdbe3429db5e580a7).
7-Zip is licensed under GNU LGPL v2.1 or later, with component-specific
BSD terms and the unRAR restriction. The installed `licenses/third-party/`
directory contains `is7z-LICENSE.txt` and `LGPL-2.1.txt`.

After installation, the CakeCam folder contains the selected edition's
`LICENSE`, this notice and `licenses/Apache-2.0.txt`. See
`runtime/LICENSE.txt` for Python and `runtime/Lib/site-packages/` for
the license files supplied by individual packages.

## Both editions

| Component | License or applicable terms |
| --- | --- |
| Python | Python Software Foundation license and bundled notices |
| pip | MIT and bundled notices |
| imgui-bundle | MIT and the terms of its bundled libraries |
| NumPy | BSD 3-Clause and bundled notices |
| OpenVINO | Apache 2.0 and bundled notices |
| OpenCV / opencv-python | Apache 2.0 for OpenCV, MIT for packaging, separate third-party notices |
| PyAV | BSD 3-Clause for the Python bindings |

CakeCam uses [FFmpeg](https://ffmpeg.org/) through PyAV. The PyAV wheel
supplies shared libraries for decoding and encoding. The OpenCV wheel
supplies an FFmpeg video I/O plugin. Setup does not install `ffmpeg.exe`.

The OpenCV wheel identifies its FFmpeg component as LGPL v2.1. The pinned
Windows x64 PyAV 18.0.0 wheel ships FFmpeg 8.1.2. Its libavcodec reports
LGPL v3 or later, but the wheel also contains **libx264 and libx265**.
[FFmpeg lists both encoders as GPL dependencies](https://github.com/FFmpeg/FFmpeg/blob/master/LICENSE.md).
Without separate commercial rights, account for GPL obligations when
distributing these binaries. See the [FFmpeg licensing guidance](https://ffmpeg.org/legal.html)
and [PyAV build sources](https://github.com/PyAV-Org/pyav-ffmpeg).

## Full only

- [Ultralytics YOLO](https://www.ultralytics.com/license), `ultralytics-thop`
  and `ultralytics-platform` use GNU AGPL v3.
- PyTorch and torchvision use BSD-style licenses with additional notices.
- NVIDIA runtime libraries remain subject to their own terms, including the
  [CUDA 12.8 agreement](https://docs.nvidia.com/cuda/archive/12.8.0/eula/index.html)
  and [cuDNN agreement](https://docs.nvidia.com/deeplearning/cudnn/backend/latest/reference/eula.html).

## Publishing binaries

Keep the license files and this notice with the distribution. For Setup,
include the matching launcher source, installer script and build instructions
in the source release. Check the is7z revision when upgrading Inno Setup.

The separate **PyInstaller** build bundles its runtime and uses the
PyInstaller bootloader under GPL v2 or later with the bootloader exception.
For that build, keep `_internal/LICENSE`, `_internal/THIRD_PARTY_NOTICES.md`
and `_internal/licenses/` together.

For **both builds**, offer the complete corresponding source alongside the
binary download at no extra charge. Include the matching CakeCam revision,
build scripts, patches and required dependency sources. If the source is
hosted separately, provide clear directions next to the download. See
section 6(d) of the applicable application license.

- For both builds, verify the distribution terms for the exact FFmpeg and
  encoder binaries. Provide matching sources, patches and build instructions
  as required. Preserve users' ability to replace LGPL libraries.
- For Full, verify that each NVIDIA library can be redistributed under its
  applicable terms alongside the AGPL application.
