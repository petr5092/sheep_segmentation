# Сборка Windows portable

Сборка выполняется из корня проекта на ARM macOS средствами Python stdlib. Windows-бинарники при сборке не запускаются. Результат предназначен для Windows x64. Работоспособность приложения необходимо отдельно проверить на Windows.

`requirements.txt` фиксирует версии Pillow и PyAV. В portable-пакет библиотеки включаются из указанных ниже Windows wheels, без `pip install` и без обращения к сети.

## Входы

Заранее поместите три файла в каталог кеша.

| Имя в кеше | Источник | SHA256 |
| --- | --- | --- |
| `python.tar.gz` | [CPython 3.12.16, python-build-standalone 20261211, Windows x64](https://github.com/astral-sh/python-build-standalone/releases/download/20261211/cpython-3.12.16%2B20261211-x86_64-pc-windows-msvc-install_only_stripped.tar.gz) | `7e10570ab4d0c7b21560f86ddf8b2214f4192a9ec4428c57b8250adab68755cd` |
| `pillow.whl` | [Pillow 12.2.0, CPython 3.12, Windows x64](https://files.pythonhosted.org/packages/5d/7b/25a221d2c761c6a8ae21bfa3874988ff2583e19cf8a27bf2fee358df7942/pillow-12.2.0-cp312-cp312-win_amd64.whl) | `7f84204dee22a783350679a0333981df803dac21a0190d706a50475e361c93f5` |
| `av.whl` | [PyAV 19.1.0, CPython 3.12 stable ABI, Windows x64](https://files.pythonhosted.org/packages/6b/d0/e684dc38aa450adc3734d3fd757d331728a90cb3e14812199ab874b7ed5d/av-19.1.0-cp312-abi3-win_amd64.whl) | `08f65c244f6101d295d0562d7fccec842322c6835559054408d5a07a47b85bd7` |

Используется штатный `w64.exe` из distlib 0.4.2, поставляемого внутри локального pip, вместе с `LICENSE.txt`. SHA256 `w64.exe` равен `7a319ffaba23a017d7b1e18ba726ba6c54c53d6446db55f92af53c279894f8ad`.

В корне проекта должны присутствовать `main.py`, `editor.py`, `images.py`, `project.py`, `interface.py`, `export.py`, `video_import.py`, `gallery.py`, `startup.py` и пользовательский `README.md`. Файл `tools/launcher-LICENSE.txt` включается в каталог `licenses` дистрибутива вместе с лицензией distlib. Лицензии runtime, Pillow и PyAV сохраняются в их исходных каталогах.

## Команда

Задайте `CACHE` как путь к каталогу с тремя загруженными файлами. Пример использует папку `build-cache` внутри проекта. Каталог distlib определяется через локальный pip командой `python3 -c` и сохраняется в `DISTLIB`. Команда лишь читает расположение установленного модуля и не обращается к сети. Если выбранный Python не содержит pip или нужную версию distlib, укажите `DISTLIB` вручную как путь к проверенной копии distlib 0.4.2 с указанным хешем `w64.exe`.

```sh
CACHE="$PWD/build-cache"
DISTLIB="$(python3 -c 'from pathlib import Path; import pip._vendor.distlib; print(Path(pip._vendor.distlib.__file__).parent)')"
python3 tools/portable.py --cache "$CACHE" --distlib "$DISTLIB"
```

Скрипт проверяет закреплённые SHA256, структуру архивов, архитектуру PE и наличие Tcl/Tk, добавляет лицензии и создаёт `dist/SheepSegmentation-Windows-x64.zip`. Существующий ZIP с этим именем заменяется. Сеть и установка системных компонентов не используются.

Распакуйте ZIP целиком и запустите `SheepSegmentation/SheepSegmentation.exe` на Windows x64. Папку `python` необходимо сохранить рядом с EXE. Проверьте запуск из пути с пробелами и кириллицей, загрузку изображения и импорт кадров из видео, редактирование маски, сохранение и повторное открытие проекта, экспорт.

## PyAV в переносимом пакете

Wheel PyAV включает `av/_bundle.pyd` и каталог `av.libs` с FFmpeg и зависимыми DLL. Они распаковываются рядом в `python/Lib/site-packages`, вместе со всеми файлами `av-19.1.0.dist-info/licenses`. Код `av/__init__.py` регистрирует `av.libs` через `os.add_dll_directory` перед импортом бинарного модуля. Отдельная установка FFmpeg не требуется.

В проверенных wheels Pillow и PyAV нет `.pth` и каталогов `.data`. Сборщик отклоняет такие элементы как непроверенные изменения структуры. Режим `-I` сохраняет стандартный `Lib/site-packages` встроенного Python. ABI3-модуль PyAV использует поставляемый `python3.dll`. Архитектура всех `.pyd` и `.dll` из wheels проверяется статически как AMD64. Эти проверки не заменяют запуск и импорт видео на Windows.

## Один EXE со встроенным примером

Сначала пересоберите portable ZIP по инструкции выше. Для следующего шага нужны Python 3.12 с Pillow, компилятор Go с лицензией в GOROOT и распакованный архив данных. В папке `dist/Sheep-Farm-Annotated/` должны лежать три каталога сцен `01-Pasture`, `02-Under-tree` и `03-Fence` с изображениями и разметкой. Фотографии в Git не хранятся. Для сборки используйте чистую копию архива, поскольку манифесты и аннотации сверяются с репозиторием побайтно.

Для сборки на macOS ARM64 использован [Go 1.27.5](https://go.dev/dl/go1.27.5.darwin-arm64.tar.gz), SHA256 архива `fc3e42ad253316ca380b8c79650e5949a2070035240bcba14020400eef19d2b0`. Укажите путь к проверенному исполняемому файлу Go.

```sh
GO="$(command -v go)"
python3 -m unittest discover -s tests -v
(cd tools/launcher && GO111MODULE=off GOPROXY=off "$GO" test .)
python3 tools/onefile.py --go "$GO"
```

Сборщик сверяет модули в ZIP с исходным кодом, собирает один учебный проект из трёх сцен, проверяет 30 кадров и 258 масок, добавляет инструкции и лицензии. Видео и прежние выгрузки в EXE не включаются. Go собирает графический загрузчик для Windows AMD64 из стандартной библиотеки. В конец EXE записывается ZIP с данными, его размер и SHA256 встроены в загрузчик. После проверки файл заменяет `dist/SheepSegmentation.exe`. Сборщик выводит SHA256 архива и готового EXE. Сборка не подписана.

При запуске загрузчик проверяет содержимое архива и локальную копию в `%LOCALAPPDATA%\SheepSegmentation\runtime\`. При повреждении кеша предыдущая папка перемещается в `Recovered runtime`. Рабочий проект `Projects\Demo` и настройки последнего сеанса `session.json` сохраняются отдельно в профиле пользователя. Проекты, созданные вручную, остаются в выбранных пользователем папках.

Для проверки реального архива передайте тесту Go переменные `SHEEP_TEST_EXE` (абсолютный путь), `SHEEP_TEST_SHA` (SHA256 встроенного ZIP) и `SHEEP_TEST_SIZE` (размер ZIP в байтах без загрузчика). Без них тест реального EXE пропускается.

На Windows 10 и 11 x64 проверьте запуск одного EXE в обычной учётной записи без сети, с пробелами и кириллицей в пути. Ожидается кадр № 20 с тремя масками. Откройте галерею, перейдите на другой кадр, измените маску, сохраните черновик и перезапустите программу. Проверьте восстановление кадра и правок, справку, импорт своего видео и экспорт PNG, COCO и YOLO. Кросс-компиляция и тесты на macOS не проверяют запуск Windows-библиотек.
