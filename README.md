# Kinéis Sensor Network

Прототип сети датчиков, передающих компактные бинарные наблюдения через Kinéis. Общий формат пакета — 20 байт; симулятор и ESP32-S3 используют один C++11-обработчик, а Python-демонстрации — общий декодер.

## Структура проекта

| Путь | Назначение |
|---|---|
| `common/parser.py` | Декодирование бинарного пакета |
| `common/reconstruction.py` | Восстановление графиков |
| `common/packet_viewer.py` | Общее окно просмотра пакета |
| `common/protocol.txt` | Описание бинарного протокола |
| `firmware/esp32s3/acoustic_mvp/` | Прошивка ESP32-S3 и общий C++ DSP-код |
| `simulator/` | Универсальный симулятор сети датчиков; сейчас реализован акустический датчик |
| `tools/` | Текстовый и графический USB/HEX-просмотрщики |
| `database/sensor_schema_v2.sql` | Схема PostgreSQL |
| `services/`, `backend/` | Зарезервированные каталоги; реализация отсутствует |

## 1. Подготовка окружения

Все команды ниже выполняются **из корня репозитория**. Примеры рассчитаны на Windows. Для Python требуется Python 3 и для сборки симулятора — `g++` с поддержкой C++11 (например, MSYS2 UCRT64, каталог `C:\msys64\ucrt64\bin` в PATH).

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

В CMD вместо `Activate.ps1` используй `.venv\Scripts\activate.bat`.
В Linux: `source .venv/bin/activate`; для GUI может понадобиться `python3-tk`.

Проверка инструментов:

```powershell
python --version
g++ --version
docker --version
docker info
```

## 2. Симулятор сети датчиков

Симулятор имеет общую модель окружающего мира, движения объектов и доставки пакетов. Сейчас реализован акустический тип датчика. Другие типы будут добавляться как отдельные модули внутри `simulator/`, а не как отдельные приложения. Задержки и потери пакетов моделируются в существующем симуляторе; отдельной симуляции спутников нет.

### Сборка C++

```powershell
python -m simulator.build
```

Параметров командной строки у `build` нет. Используется `g++` или компилятор из переменной окружения `CXX`. Результат — `acoustic.dll` (Windows), `libacoustic.so` (Linux) либо `libacoustic.dylib` (macOS) в `simulator/`.

После переноса в `simulator/` путь к прошивке в `simulator/build.py` должен начинаться с `ROOT.parent`, а импорт сборщика в `simulator/simulation/processors/acoustic.py` — с `from ...build import LIB, build, needs_build`.

Исходники `acoustic.cpp` и `acoustic.h` берутся непосредственно из `firmware/esp32s3/acoustic_mvp/`, `bridge.cpp` — из симулятора. При генерации библиотека автоматически собирается, если отсутствует или эти исходники/скрипт сборки изменились. Копии DSP-исходников не нужны.

### Генерация

```powershell
python -m simulator.main
python -m simulator.main --save-raw
```

Первая команда использует настройки `config.json`, вторая принудительно сохраняет исходные ADC-отсчёты для сравнения с восстановленным сигналом. В текущем конфиге `save_raw_adc` уже включён.

### Просмотр результатов

```powershell
python -m simulator.main --mode view
python -m simulator.main --mode view --device A02
```

Просмотр не запускает повторную генерацию. `--device` выбирает начальный объект; `Inspect packet` открывает общее окно `PacketViewer`.

### Все параметры запуска

| Параметр | По умолчанию | Описание |
|---|---|---|
| `--mode generate` | `generate` | Генерация наблюдений и запись результатов |
| `--mode view` | — | Открытие уже сохранённых результатов |
| `--config PATH` | `simulator/config.json` | JSON-конфиг генерации; при просмотре используется как запасной вариант, если нет `scenario.json` |
| `--output PATH` | `simulator/output/` | Каталог записи или чтения результатов |
| `--device ID` | Первый датчик | Начальный выбранный объект в режиме просмотра |
| `--save-raw` | Не задан | Принудительно включить сохранение исходных ADC при генерации |
| `-h`, `--help` | — | Справка CLI |

Пример сохранения отдельного запуска и его просмотра:

```powershell
python -m simulator.main --config simulator/config.json --output runs/demo01 --save-raw
python -m simulator.main --mode view --output runs/demo01 --device A01
python -m simulator.main --help
```

При повторной генерации в тот же каталог результаты перезаписываются, предыдущие `raw_*.u16` удаляются. Для сохранения нескольких запусков указывай разные `--output`.

### Основные параметры config.json

| Ключ | Назначение | Текущее значение |
|---|---|---|
| `simulation.seed` | Seed случайных чисел | `42` |
| `simulation.start_utc` | Начальное время UTC | `2026-01-01T12:00:00Z` |
| `simulation.duration_s` | Длительность, с | `900` |
| `simulation.interval_ms` | Интервал наблюдения, мс | `60000` |
| `simulation.save_raw_adc` | Сохранять исходные отсчёты | `true` |
| `simulation.truth_step_s` | Шаг сохранения координат, с | `0.5` |
| `devices` | Конфигурация датчиков | Массив |
| `sources` | Конфигурация источников | Массив |
| `acoustic` | Параметры акустической модели | Объект |
| `communication` | Параметры доставки пакетов | Объект |

Длительность должна содержать целое число интервалов; интервал больше нуля и не превышает 180000 мс. Начало должно иметь точность не хуже целых миллисекунд.

### Выходные файлы

| Файл | Содержимое |
|---|---|
| `packets.jsonl` | Только доставленные пакеты |
| `observations.jsonl` | Все наблюдения, включая потерянные, и диагностическое декодирование |
| `ground_truth.jsonl` | Координаты объектов симуляции |
| `scenario.json` | Снимок конфигурации запуска |
| `raw_manifest.json` | Соответствие исходных ADC-файлов датчикам |
| `raw_*.u16` | Исходные ADC, если сохранение включено |

## 3. USB и HEX-просмотрщики

Скорость USB Serial фиксирована: 115200 baud. Перед запуском закрой Arduino Serial Monitor и другие программы, использующие тот же COM-порт.

Список доступных портов:

```powershell
python -m serial.tools.list_ports
```

Текстовый просмотрщик — JSON с декодированным пакетом и диагностические строки:

```powershell
python -m tools.read_serial COM3
```

Параметры: `port` — обязательный COM-порт; `-h` / `--help` — справка. На Linux можно указать, например, `/dev/ttyUSB0`.

Графический просмотрщик (USB):

```powershell
python -m tools.read_serial_plot COM3
```

Просмотр отдельного HEX-пакета без подключения платы:

```powershell
python -m tools.read_serial_plot
```

Вставь 40 HEX-символов и нажми `Open HEX`.

| Параметр графического просмотрщика | По умолчанию | Описание |
|---|---|---|
| `port` | Не задан | COM-порт; без него — offline HEX-режим |
| `--interval-ms N` | `60000` | Номинальная длительность наблюдения, мс; допустимо 1–180000 |
| `-h`, `--help` | — | Справка |

Пример для пакета с интервалом 15 секунд:

```powershell
python -m tools.read_serial_plot --interval-ms 15000
python -m tools.read_serial_plot COM3 --interval-ms 15000
python -m tools.read_serial_plot --help
python -m tools.read_serial --help
```

Параметр `--interval-ms` меняет интерпретацию пакета в просмотрщике, а не интервал прошивки. У USB/HEX-просмотрщика ось последовательности условная, не восстановленное абсолютное UTC-время. Оба Serial-просмотрщика отвечают на запросы `RTC?` и `TIME?`.

## 4. Прошивка ESP32-S3

Открой `firmware/esp32s3/acoustic_mvp/acoustic_mvp.ino` в Arduino IDE.

- Arduino-ESP32 3.x, плата `ESP32S3 Dev Module`, CPU 240 MHz.
- Для USB-UART разъёма: `USB CDC On Boot = Disabled`.
- Установи библиотеку `Ds1302` by Rafa Couto. KIM1-библиотека уже находится в папке скетча.
- Выбери COM-порт, скомпилируй и загрузи скетч.

Настройки в начале `.ino` (это константы компиляции, не CLI):

| Константа | По умолчанию | Назначение |
|---|---|---|
| `OUTPUT_MODE` | `MODE_BOTH` | `MODE_SERIAL` (1) — пакеты USB, `MODE_KINEIS` (2) — пакеты Kinéis, `MODE_BOTH` (3) — оба канала |
| `USE_RTC` | `1` | Использование DS1302 |
| `RTC_SYNC_FROM_USB` | `0` | `1` — принудительная синхронизация RTC через USB при запуске |
| `MIC_TEST` | `0` | `1` — диагностика микрофона вместо отправки пакетов |
| `PROFILE` | `1` | Вывод времени обработки |
| `INTERVAL_MS` | `60000` | Номинальный интервал наблюдения, мс |

При `MODE_KINEIS` диагностические сообщения по USB остаются доступны. Для автономной работы RTC должен содержать UTC. Для синхронизации установи `RTC_SYNC_FROM_USB=1`, прошей плату и запусти любой Serial-просмотрщик, затем верни `0` и повторно прошей. Интервал прошивки не меняется из Python; произвольные значения `INTERVAL_MS` ограничены размером блока и ёмкостью огибающей.

## 5. PostgreSQL в Docker

Первое создание контейнера (если его ещё нет):

```powershell
docker run -d --name acoustic-db --restart unless-stopped -e POSTGRES_DB=acoustic -e POSTGRES_PASSWORD=postgres -p 127.0.0.1:5433:5432 -v acoustic_pgdata:/var/lib/postgresql/data postgres:17
```

Параметры подключения: `127.0.0.1:5433`, база `acoustic`, пользователь `postgres`, пароль `postgres` (если не менялся). Порт доступен только локально. Пароль предназначен для локальной разработки.

### Создание таблиц

Выполни один раз для пустой базы:

```powershell
docker cp database/sensor_schema_v2.sql acoustic-db:/tmp/schema.sql
docker exec acoustic-db psql -U postgres -d acoustic -v ON_ERROR_STOP=1 -f /tmp/schema.sql
```

Проверка таблиц и управление контейнером:

```powershell
docker exec acoustic-db psql -U postgres -d acoustic -c "\dt"
docker ps -a
docker port acoustic-db
docker logs acoustic-db
docker stop acoustic-db
docker start acoustic-db
```

Интерактивная SQL-консоль (`\q` — выход):

```powershell
docker exec -it acoustic-db psql -U postgres -d acoustic
```

### Пересоздание базы (удаляет ВСЕ данные)

Только если нужно начать с пустой базы:

```powershell
docker exec acoustic-db psql -U postgres -d postgres -c "DROP DATABASE IF EXISTS acoustic WITH (FORCE);"
docker exec acoustic-db psql -U postgres -d postgres -c "CREATE DATABASE acoustic;"
```

Затем повторно выполни команды создания таблиц. Контейнер и volume удалять не нужно. Переменная `POSTGRES_PASSWORD` задаёт пароль только при первой инициализации volume.

## 6. Docker-образы и состояние серверной части

Python-приложения можно запускать независимо и в будущем помещать в отдельные контейнеры с общим образом. При сборке Docker-образов build context — корень репозитория (`context: .`), чтобы Dockerfile мог получить `common/` и необходимые исходники из других каталогов. Для акустического модуля симулятору нужны общие DSP-файлы, остальным Python-компонентам — только соответствующие Python-модули.

Dockerfile и Compose пока не созданы. Импорт JSONL в PostgreSQL, Kinéis API collector, event processor и C# backend пока не реализованы в этом архиве. Общий парсер пока возвращает коды бинарного протокола, а не полную модель БД.

## 7. Правило ведения README

При добавлении или изменении компонента обновлять этот README в том же изменении проекта: команда запуска из корня, все параметры и их значения по умолчанию, примеры, необходимые зависимости и входные/выходные файлы. Указывать, какие компоненты и команды пока не реализованы. Не документировать предполагаемые параметры как работающие.
