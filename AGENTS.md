# Паспорт проекта: schedule-bot-universal

## Суть проекта

Telegram-бот учебного расписания для студентов и преподавателей. Основное расписание на 4 курса загружается из PDF-файлов, ежедневные замены (включая учебную практику и переносы кабинетов) — из DOCX на публичном Яндекс.Диске, а срочные объявления — с сайта колледжа (`sask64.gosuslugi.ru`). Бот поддерживает личные чаты, групповые чаты и темы (threads), автоотправку расписания на завтра при появлении файла замен и персональные подписки на календарь (`.ics`) через встроенный HTTP-сервер.

## Стек технологий

- **Язык и рантайм:** Python 3.12 / 3.13 (проверяется в CI и `install-ubuntu.sh`).
- **Стандартная библиотека (без фреймворков):** `urllib.request` / `http.client` (Telegram Bot API и Яндекс.Диск), `http.server` (`.ics`-календарь), `sqlite3`, `concurrent.futures.ThreadPoolExecutor`, `unittest`, `zoneinfo`, `html.parser`.
- **Зависимости (`requirements.txt`):** `pdfplumber==0.11.10` (разбор таблиц PDF), `tzdata==2026.5` (часовые пояса), `defusedxml==0.7.1` (безопасный разбор XML из DOCX).
- **Инструменты разработки (`requirements-dev.txt`):** `ruff==0.16.10`, `bandit==1.9.4`, `pip-audit==2.10.1`.
- **CI и деплой:** GitHub Actions (`.github/workflows/quality.yml`), Dependabot (`.github/dependabot.yml`), `install-ubuntu.sh` (Ubuntu 24.04 / Debian 13, systemd-служба `schedule-bot`).

## Команды

Сборка не требуется (чистый Python).

### Подготовка и запуск (Windows PowerShell)
- Настройка окружения *(не проверялось в песочнице)*:
  ```powershell
  python -m venv .venv
  .\.venv\Scripts\Activate.ps1
  python -m pip install -r requirements.txt
  python -m pip install -r requirements-dev.txt
  Copy-Item .env.example .env
  ```
- Запуск бота *(не проверялось в песочнице)*: `.\.venv\Scripts\python.exe main.py`

### Деплой (Linux, Ubuntu 24.04 / Debian 13)
- Установка/обновление службы systemd *(не проверялось в песочнице)*: `sudo bash install-ubuntu.sh`

### Проверки, тесты и линтеры
- Линтер Ruff *(проверено, pass — `ruff 0.16.10`)*: `.\.venv\Scripts\ruff.exe check app tests main.py`
- Проверка форматирования Ruff *(проверено, pass — 38 файлов)*: `.\.venv\Scripts\ruff.exe format --check app tests main.py`
- Юнит-тесты *(не проверялось в песочнице: нет доступа к Python вне workspace)*: `python -m unittest discover -s tests -v`
- Проверки парсера на реальных PDF *(не проверялось)*: задать `SCHEDULE_PDF_DIR` перед запуском `unittest`
- Статический анализ безопасности *(не проверялось)*: `python -m bandit -r app`
- Аудит зависимостей *(не проверялось; требует сеть)*: `python -m pip_audit -r requirements.txt`
- Синтаксис скрипта деплоя на Linux *(не проверялось)*: `bash -n install-ubuntu.sh`

## Структура каталогов

```text
.
├── main.py                      # Точка входа: Config.from_env(), логирование, Bot(config).run()
├── requirements.txt             # Runtime-зависимости (зафиксированные версии)
├── requirements-dev.txt         # Dev/CI-зависимости (ruff, bandit, pip-audit)
├── .env.example                 # Шаблон переменных окружения и дефолтных значений
├── install-ubuntu.sh            # Скрипт установки/обновления systemd-службы на Debian/Ubuntu
├── .github/
│   ├── workflows/quality.yml    # CI: ruff check/format, bash -n, bandit, pip-audit, unittest (3.12/3.13)
│   └── dependabot.yml           # Еженедельные обновления pip и github-actions
├── app/
│   ├── bot.py                   # Основной цикл long-polling, планировщик обновлений и systemd READY=1
│   ├── config.py                # Загрузка .env и валидация Config
│   ├── storage.py               # SQLite (bot.sqlite3), миграции и пути к кэшу (schedule_cache.json)
│   ├── pdf_parser.py            # Разбор PDF-таблиц расписания (pdfplumber, PARSER_VERSION=6)
│   ├── schedule_service.py      # Загрузка 4-курсового комплекта PDF с Яндекс.Диска и кэширование
│   ├── replacement_service.py   # Загрузка и парсинг DOCX-замен (defusedxml, практика, переносы кабинетов)
│   ├── schedule_calculator.py   # Единый расчёт расписания для группы или преподавателя с заменами
│   ├── teacher_schedule.py      # Нормализация ФИО преподавателей и сбор их расписания по всем группам
│   ├── schedule_formatter.py    # HTML-форматирование расписания на день и неделю для Telegram
│   ├── announcement_service.py  # Парсинг объявлений с сайта колледжа и их форматирование
│   ├── autopost.py              # Автоотправка расписания на завтра и объявлений с дедупликацией по хешу
│   ├── calendar_service.py      # Генерация RFC 5545 .ics и локальный HTTPServer на 127.0.0.1:CALENDAR_PORT
│   ├── telegram_api.py          # Клиент Telegram Bot API поверх urllib (принудительный IPv4)
│   ├── telegram_queue.py        # Приоритетная очередь отправки с rate-limit (глобальным и per-chat FIFO)
│   ├── telegram_handlers.py     # Обработка команд (/setup, /today, /tomorrow, /date, /menu, /help) и callback
│   ├── telegram_menu.py         # Интерактивное inline-меню (в памяти до 1000 сессий) и разовый просмотр
│   ├── command_guard.py         # Ограничение частоты и дедупликация входящих команд до executor
│   ├── yandex_disk.py           # Клиент публичного API Яндекс.Диска с проверкой HTTPS и лимитами размера
│   └── logging_config.py        # Ротация data/logs/bot.log, UTC-время, маскирование токенов, безопасный traceback
├── tests/                       # Набор тестов на unittest (test_*.py, menu_helpers.py, fixtures/)
└── data/                        # Runtime-данные (в .gitignore): bot.sqlite3, schedule_cache.json, logs/
```

## Архитектура и принцип работы

1. **Инициализация (`main.py` → `Bot.initialize`):** читается `.env` (`Config.from_env`), настраивается логирование, обновляется кэш основного расписания (`ScheduleRepository.refresh`), проверяется соответствие семестра и `NUMERATOR_WEEK_START`, регистрируются команды в Telegram, при заданном `CALENDAR_PUBLIC_URL` поднимается `CalendarService` (HTTP-сервер для `/calendar/<token>.ics`).
2. **Основной цикл (`Bot.run`):** long-polling через `TelegramAPI` (только IPv4); входящие апдейты фильтруются `CommandGuard` и обрабатываются в `ThreadPoolExecutor` (`TelegramHandlers`, `TelegramMenu`). Исходящие сообщения проходят через `TelegramSendQueue` с приоритетом ответов пользователю над автоотправкой.
3. **Фоновые задачи:** периодическое обновление PDF-расписания (по умолчанию раз в 60 мин, переразбираются только изменённые файлы) и проверка замен/объявлений (`AutopostService`, раз в 10 мин). Повторная отправка в чат выполняется только при изменении SHA-256 отпечатка расписания выбранной цели.
4. **Хранение данных:** `data/schedule_cache.json` (разобранное основное расписание) и `data/bot.sqlite3` (таблицы `bindings`, `sent_autoposts`, `calendar_subscriptions`, `calendar_preferences`, `calendar_days`, `site_announcement`, `sent_announcements`). Сессии меню хранятся только в оперативной памяти.
5. **Внешние API:** Telegram Bot API (`api.telegram.org`), публичный API Яндекс.Диска (`cloud-api.yandex.net/v1/disk/public/resources*`), веб-страница объявлений (`ANNOUNCEMENT_URL`).

## Конфигурация

Переменные задаются в `.env` (шаблон — `.env.example`):

- `TELEGRAM_BOT_TOKEN` — *(обязательная)* токен Telegram-бота.
- `NUMERATOR_WEEK_START` — *(обязательная)* понедельник недели-числителя (`YYYY-MM-DD`); должен совпадать с семестром PDF.
- `SCHEDULE_YANDEX_URL` — публичная ссылка на папку Яндекс.Диска с PDF основного расписания.
- `REPLACEMENTS_YANDEX_URL` — публичная ссылка на папку Яндекс.Диска с DOCX замен.
- `BOT_TIMEZONE` — часовой пояс (по умолчанию `Europe/Saratov`).
- `CALENDAR_PUBLIC_URL` — публичный HTTPS-origin для `.ics`-ссылок (пустое значение отключает календарь).
- `CALENDAR_PORT` — локальный порт HTTP-сервера календаря за reverse proxy (по умолчанию `8765`).
- `EXPECTED_SEMESTER` — жёсткая проверка семестра (если пусто, вычисляется из `NUMERATOR_WEEK_START`).
- `SCHEDULE_REFRESH_MINUTES` — интервал проверки PDF в минутах (минимум 5, по умолчанию `60`).
- `REPLACEMENT_CHECK_MINUTES` — интервал проверки замен в минутах (минимум 1, по умолчанию `10`).
- `AUTOPOST_ENABLED` — включение автоотправки (`true`/`false`, по умолчанию `true`).
- `ANNOUNCEMENT_URL` — URL страницы объявлений (по умолчанию `https://sask64.gosuslugi.ru/`).
- `ANNOUNCEMENT_IGNORED_TITLES` — *(опционально, есть в `config.py`)* список игнорируемых заголовков через запятую.
- `BOT_WORKERS` — число потоков обработки обновлений (`2..16`, по умолчанию `4`).
- `TELEGRAM_MESSAGES_PER_SECOND` — лимит отправки сообщений в секунду (`1..25`, по умолчанию `20`).
- `TELEGRAM_QUEUE_SIZE` — максимальный размер очереди отправки (`100..10000`, по умолчанию `1000`).
- `LOG_LEVEL` — уровень логирования (`INFO` и др.).
- `DATA_DIR` — каталог для БД, кэша и логов (по умолчанию `data`).

## Соглашения и правила для агентов

- **Секреты и runtime-данные:** никогда не читать, не логировать и не коммитить `.env` и содержимое `data/` (БД, кэш, логи). В логах запрещено выводить текст исключений, исходники, локальные переменные и токены — используйте `RedactingFormatter` и `safe_traceback`.
- **Безопасность и сеть:** все внешние загрузки выполняются только по HTTPS с контролем размера (`yandex_disk._read_url`), XML из DOCX разбирается только через `defusedxml`, в HTML-сообщениях Telegram обязателен `html.escape`. Изменения в `app/` должны проходить `bandit -r app`.
- **Стиль кода и форматирование:** без сторонних фреймворков, стандартный `ruff check` и `ruff format --check` (конфига `pyproject.toml` нет — используются настройки Ruff по умолчанию), аннотации типов с `from __future__ import annotations`.
- **Тесты:** пишутся на `unittest` в `tests/test_*.py` без реальных сетевых вызовов (мокируются HTTP-ответы и файловые фикстуры). Любые изменения в парсере, меню, календаре, очереди или автоотправке должны сопровождаться тестами.
- **Особенности проекта:** при изменении формата разобранного PDF-расписания проверяйте `PARSER_VERSION` в `app/pdf_parser.py` и `CACHE_SCHEMA_VERSION` в `app/schedule_service.py`; для `TelegramAPI` сохраняйте принудительный IPv4.
