# Сборка Windows portable

Сборка выполняется из корня проекта на ARM macOS средствами Python stdlib. Windows-бинарники при сборке не запускаются. Результат предназначен для Windows x64. Работоспособность приложения необходимо отдельно проверить на Windows.

`requirements.txt` фиксирует версию Pillow. В portable-пакет библиотека включается из указанного ниже Windows wheel, без `pip install` и без обращения к сети.

## Входы

Заранее поместите два файла в каталог кеша.

| Имя в кеше | Источник | SHA256 |
| --- | --- | --- |
| `python.tar.gz` | [CPython 3.12.16, python-build-standalone 20261211, Windows x64](https://github.com/astral-sh/python-build-standalone/releases/download/20261211/cpython-3.12.16%2B20261211-x86_64-pc-windows-msvc-install_only_stripped.tar.gz) | `7e10570ab4d0c7b21560f86ddf8b2214f4192a9ec4428c57b8250adab68755cd` |
| `pillow.whl` | [Pillow 12.2.0, CPython 3.12, Windows x64](https://files.pythonhosted.org/packages/5d/7b/25a221d2c761c6a8ae21bfa3874988ff2583e19cf8a27bf2fee358df7942/pillow-12.2.0-cp312-cp312-win_amd64.whl) | `7f84204dee22a783350679a0333981df803dac21a0190d706a50475e361c93f5` |

Используется штатный `w64.exe` из distlib 0.4.2, поставляемого внутри локального pip, вместе с `LICENSE.txt`. SHA256 `w64.exe` равен `7a319ffaba23a017d7b1e18ba726ba6c54c53d6446db55f92af53c279894f8ad`.

В корне проекта должны присутствовать `main.py`, `editor.py`, `images.py`, `project.py`, `interface.py`, `export.py` и пользовательский `README.md`. Файл `tools/launcher-LICENSE.txt` включается в каталог `licenses` дистрибутива вместе с лицензией distlib. Лицензии runtime и Pillow сохраняются в их исходных каталогах.

## Команда

Задайте `CACHE` как путь к каталогу с двумя загруженными файлами. Пример использует папку `build-cache` внутри проекта. Каталог distlib определяется через локальный pip командой `python3 -c` и сохраняется в `DISTLIB`. Команда лишь читает расположение установленного модуля и не обращается к сети. Если выбранный Python не содержит pip или нужную версию distlib, укажите `DISTLIB` вручную как путь к проверенной копии distlib 0.4.2 с указанным хешем `w64.exe`.

```sh
CACHE="$PWD/build-cache"
DISTLIB="$(python3 -c 'from pathlib import Path; import pip._vendor.distlib; print(Path(pip._vendor.distlib.__file__).parent)')"
python3 tools/portable.py --cache "$CACHE" --distlib "$DISTLIB"
```

Скрипт проверяет закреплённые SHA256, структуру архивов, архитектуру PE и наличие Tcl/Tk, добавляет лицензии и создаёт `dist/SheepSegmentation-Windows-x64.zip`. Существующий ZIP с этим именем заменяется. Сеть и установка системных компонентов не используются.

Распакуйте ZIP целиком и запустите `SheepSegmentation/SheepSegmentation.exe` на Windows x64. Папку `python` необходимо сохранить рядом с EXE. Проверьте запуск из пути с пробелами и кириллицей, загрузку изображения, редактирование маски, сохранение и повторное открытие проекта, экспорт.
