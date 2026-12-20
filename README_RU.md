<!--
Copyright 2026 Vlad Kolmogorov
SPDX-License-Identifier: Apache-2.0
-->

<p align="center">
  <img width="80%" alt="CakeCam" src="docs/banner-dark.png#gh-dark-mode-only" />
  <img width="80%" alt="CakeCam" src="docs/banner-light.png#gh-light-mode-only" />
</p>

<p align="center">
  <a href="README.md" lang="en">English</a> · <strong>Русский</strong>
</p>

CakeCam с помощью YOLO следит за роботами с верхней камеры и автоматически
переключает OBS на камеру, которая показывает нужный участок арены.

https://github.com/user-attachments/assets/b46b1420-c0c1-4d22-a46c-9506af353f02

## Как это работает

- **Источник видео** — камера над ареной или видеофайл.
- **YOLO** находит роботов на арене. В окне просмотра виден весь кадр.
- **Зоны переключения** определяют, какую камеру вывести в эфир, по числу
  роботов в каждой зоне. Таймеры ограничивают частоту смены планов.
- **Запись** сохраняет полный кадр без разметки в MKV, а результаты
  детекции для каждого кадра — в отдельный файл `.jsonl`.

**Стек** — Python 3.11, imgui-bundle, OpenCV, Ultralytics, OpenVINO,
PyAV (FFmpeg), OBS WebSocket v5.

[Архитектура](ARCHITECTURE_RU.md)

## Скачать

Скачайте и запустите [CakeCam-Setup.exe](https://github.com/Vlad326/CakeCam/releases)
на **Windows 10 или 11 (x64)**. Установщик сам загрузит Python и зависимости.

- **CPU Only** (≈ 0,5 ГБ после установки) запускает модели `.onnx` на процессоре через OpenVINO.

- **Full** (≈ 6,5 ГБ после установки) также поддерживает модели `.pt` через PyTorch.
  Для ускорения на GPU нужны видеокарта NVIDIA и драйвер с поддержкой CUDA 12.8.

На время установки потребуется 3 ГБ свободного места для CPU Only или 20 ГБ для Full.

Модели для распознавания роботов в комплект не входят.
Чтобы сменить редакцию, сначала удалите текущую.

## Первый запуск

1. В разделе **Main Camera** выберите камеру DirectShow и нажмите **Apply**
   или откройте видеофайл.

2. В разделе **YOLO** выберите свою модель.

3. Включите **Edit on video** и обведите арену. Нажмите **Enter**, чтобы
   замкнуть контур, и **N**, чтобы начать новую зону. Назначьте каждой зоне ID камеры.

4. Создайте в OBS по сцене для каждой камеры, включая верхнюю.
   Используйте имена вида `AICam_<ID камеры>`, например `AICam_0` и `AICam_1`.

5. В OBS откройте **Инструменты → Настройки сервера WebSocket** и включите сервер.
   Введите параметры подключения в CakeCam и включите **Auto switch**.

> [!TIP]
> Чтобы проверить переключение камер с ID 0, 1 и 2, вместо шага 4 импортируйте
> [CakeCam.json](docs/CakeCam.json) через **Коллекция сцен → Импорт** в OBS.
> Выберите **CakeCam Demo**, затем включите **Auto switch**.

> [!WARNING]
> Не публикуйте `config.ini`. CakeCam сохраняет в нём пароль OBS открытым текстом.

## Запуск из исходников

Клонируйте репозиторий в PowerShell на Windows.

```powershell
git clone https://github.com/Vlad326/CakeCam.git
cd CakeCam
```

Создайте виртуальное окружение с Python 3.11 x64, установите зависимости и запустите CakeCam.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install -r requirements-yolo.txt
python main.py
```

Для CPU Only замените вторую команду `pip` на `pip install openvino==2026.5.0`.
Если нужны только просмотр и запись, пропустите эту команду.

<details>
<summary>Тесты и сборка под Windows</summary>

```powershell
pip install -r requirements-dev.txt
python -m pytest -q
```

В окружении Full установите PyInstaller и выполните команду для нужной редакции.

```powershell
pip install pyinstaller
pyinstaller CakeCam.spec --noconfirm                # Full
pyinstaller CakeCam.spec --noconfirm -- --cpu-only  # CPU Only
```

Храните `CakeCam.exe` и папку `_internal/` вместе. Библиотеки FFmpeg входят
в состав PyAV. Отдельный `ffmpeg.exe` не нужен.

[Сборка установщика](installer/README.md) · [Условия распространения](THIRD_PARTY_NOTICES.md)

</details>

## Крашилово

CakeCam разработан специально для «Крашилово» — соревнований по боям роботов в Пушкине.
Во время трансляции программа проработала **около 7 часов без перебоев**.

[Сайт](https://crashilovo.ru/) · [ВКонтакте](https://vk.com/bro_robotics) · [Telegram](https://t.me/bro_robotics)

## Лицензия

Исходный код CakeCam распространяется под лицензией [Apache 2.0](LICENSE).
Для приложения CPU Only действует [GPL v3](licenses/GPL-3.0.txt),
для Full — [AGPL v3](licenses/AGPL-3.0.txt).

[Лицензии сторонних компонентов](THIRD_PARTY_NOTICES.md)

© 2026 Влад Колмогоров ([Vlad326](https://github.com/Vlad326)).
