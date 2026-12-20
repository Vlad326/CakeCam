# -*- mode: python ; coding: utf-8 -*-
# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

# Build Full or CPU Only with OpenVINO.
#
# Use main.py for package-relative imports and freeze_support on Windows. Collect Ultralytics
# explicitly because the detector imports it in a child process.

# PyInstaller CakeCam.spec --noconfirm
# PyInstaller CakeCam.spec --noconfirm -- --cpu-only

import sys
from importlib import metadata
from pathlib import Path

from importlib.util import find_spec
from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs

if sys.argv[1:] not in ([], ['--cpu-only']):
    raise SystemExit('Usage: pyinstaller CakeCam.spec [-- --cpu-only]')
CPU_ONLY = '--cpu-only' in sys.argv[1:]

# --------------------------------------------------------------------------
# Collect dependencies missed by static analysis.
# --------------------------------------------------------------------------

datas, binaries, hiddenimports = [], [], []
excludes, runtime_hooks = ['tensorrt'], []
assets = Path(SPECPATH) / 'assets'
datas.append((str(assets / 'CakeCam.ico'), 'assets'))
datas.append((str(assets / 'app_settings' / 'icon.png'), 'assets/app_settings'))

# Select the application license by edition. Original source remains under Apache 2.0.
root = Path(SPECPATH)
app_license = root / 'licenses' / ('GPL-3.0.txt' if CPU_ONLY else 'AGPL-3.0.txt')
datas += [
    (str(root / 'THIRD_PARTY_NOTICES.md'), '.'),
    (str(root / 'licenses/third-party'), 'licenses/third-party'),
    (str(Path(sys.base_prefix) / 'LICENSE.txt'), 'licenses/python'),
]
if not CPU_ONLY:
    # Full also includes GPL and LGPL v3 components.
    datas.append((str(root / 'licenses/GPL-3.0.txt'), 'licenses'))

# Collect imgui_bundle with its native Dear ImGui, hello_imgui and immvision backends.
d, b, h = collect_all('imgui_bundle')
datas += d; binaries += b; hiddenimports += h

# Use the standard torch and torchvision hooks. collect_all duplicates DLLs and bundles large
# development files deliberately excluded by those hooks.

if CPU_ONLY:
    # Block indirect imports from a Full build environment too.
    excludes += ['torch', 'torchvision', 'torchaudio', 'ultralytics', 'nvidia',
                 'openvino.tools']
    runtime_hooks.append(str(Path(SPECPATH) / 'hooks' / 'pyi_rth_cpu_only.py'))

    # Include only necessary OpenVINO plugins. collect_all would pull in GPU and NPU
    # components as data.
    required = {'openvino.dll', 'openvino_intel_cpu_plugin.dll', 'openvino_onnx_frontend.dll'}
    ov_libs = collect_dynamic_libs('openvino')
    missing = required - {Path(src).name.lower() for src, _ in ov_libs}
    if missing:
        raise SystemExit('The --cpu-only build requires OpenVINO. Missing files: ' + ', '.join(sorted(missing)))
    binaries += [(src, dst) for src, dst in ov_libs
                 if Path(src).name.lower() in required or Path(src).name.lower().startswith('tbb')]
    hiddenimports.append('openvino')
else:
    # Ultralytics resolves model names from YAML.
    d, b, h = collect_all('ultralytics')
    datas += d; binaries += b; hiddenimports += h
    hiddenimports += [
        'ultralytics',
        'ultralytics.models.yolo.detect',
        'ultralytics.nn.tasks',
        'torchvision.ops',
        'torchvision.models',
    ]

    # OpenVINO is optional in the Full build.
    try:
        d, b, h = collect_all('openvino')
    except Exception:
        pass
    else:
        datas += d; binaries += b; hiddenimports += h

# The PyAV hook collects modules and av.libs DLLs for both editions.
if find_spec("av") is None:
    raise SystemExit("Video recording requires PyAV. Install it from requirements.txt.")

# --------------------------------------------------------------------------
# Analysis and build
# --------------------------------------------------------------------------

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=runtime_hooks,
    excludes=excludes + [
        # Unused imgui_bundle extras
        'imgui_bundle.imgui_terminal',
        # Optional torch features require TensorBoard.
        'torch.utils.tensorboard',
        'tensorboard',

        # Exclude indirect dependencies unused by predict().
        # ultralytics.utils -> sentry_sdk -> hook -> django / DRF / psycopg
        'sentry_sdk', 'django', 'rest_framework',
        'psycopg', 'psycopg2', 'psycopg_binary',
        # torch.testing._internal / torch.onnx -> transformers -> datasets -> nltk
        # The NLTK hook adds 3.4 GB of corpora.
        'transformers', 'datasets', 'nltk',
        'timm', 'pyarrow', 'boto3', 'botocore', 's3transfer',
        'label_studio', 'label_studio_sdk',
        # Skip lazy plotting, benchmark and data frame dependencies.
        'matplotlib', 'scipy', 'polars', 'pandas',
        # imgui_bundle demo dependencies
        'pygame', 'OpenGL',
    ],
    noarchive=False,
    optimize=0,
)

# Keep video libraries without bundling the FFmpeg executable.
for entries in (a.binaries, a.datas):
    entries[:] = [entry for entry in entries if Path(entry[0]).name.lower() != 'ffmpeg.exe']

a.datas += [
    ('LICENSE', str(app_license), 'DATA'),
    (str(Path('licenses') / 'Apache-2.0.txt'), str(root / 'LICENSE'), 'DATA'),
]

# Collect licenses for direct and indirect packages present in this build. Preserve paths to
# avoid name collisions.
modules = {name.split('.')[0] for name, _, _ in a.pure}
modules.update(Path(name).parts[0].split('.')[0] for name, _, _ in a.binaries)
owners = metadata.packages_distributions()
packages = {'pyinstaller'}
sources = {Path(src) for _, src, _ in a.pure + a.binaries if src}
for module in modules:
    candidates = owners.get(module, ())
    for package in candidates:
        # Several packages can share the google namespace.
        if len(candidates) > 1:
            files = metadata.files(package) or ()
            if not any(item.locate() in sources for item in files):
                continue
        packages.add(package)

for package in sorted(packages):
    dist = metadata.distribution(package)
    for item in dist.files or ():
        if len(item.parts) < 2 or not item.parts[0].endswith('.dist-info'):
            continue
        if item.parts[1] != 'licenses' and not item.name.upper().startswith(
                ('LICENSE', 'COPYING', 'NOTICE', 'AUTHORS')):
            continue
        if item.suffix.lower() not in ('', '.txt', '.md', '.rst'):
            continue
        source = Path(dist.locate_file(item))
        if source.is_file():
            target = Path('licenses') / f'{package}-{dist.version}' / Path(*item.parts[1:])
            a.datas.append((str(target), str(source), 'DATA'))

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='CakeCam',
    icon=str(assets / 'CakeCam.ico'),
    version=str(Path(SPECPATH) / 'version_info.txt'),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,                    # Disable UPX to protect CUDA libraries.
    console=False,                # Enable the console for debugging.
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='CakeCam-CPU' if CPU_ONLY else 'CakeCam',
)
