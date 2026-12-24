# Windows 11 агент Screen Time — памятка по запуску

Один Python-скрипт без сторонних библиотек: меряет время переднего
окна, вычитает простой (idle), копит дневной итог и отправляет
**тот же JSON-формат**, что и iPhone Shortcut, в
`POST /api/v1/screen-time/reports` с `Authorization: Bearer <DEVICE_TOKEN>`.

## Структура

```
agents/windows/
├── screen_time_agent.py   # скрипт запуска (сбор + отправка)
├── agent_logic.py         # чистая логика: агрегация, idle, офлайн-очередь (покрыта pytest)
├── .env.example           # шаблон настроек (без секретов)
└── README.md
```

## Установка (один раз)

1. Установите Python 3.11+ с python.org (галочка «Add to PATH»).
2. Скопируйте папку `agents/windows` на компьютер.
3. Создайте рядом файл `.env` по образцу `.env.example`:

```env
API_BASE_URL=https://<ваш-домен>
DEVICE_TOKEN=<токен устройства из бота/Mini App>
SYNC_INTERVAL_SECONDS=60
IDLE_THRESHOLD_SECONDS=90
```

Никакие адреса и ключи в код не зашиты — только этот `.env`.

## Запуск

```bat
:: один цикл (удобно для Планировщика задач)
python screen_time_agent.py --dry-run
python screen_time_agent.py --once

:: постоянный режим
python screen_time_agent.py
```

- `--dry-run` — печатает итоговый JSON, ничего не отправляет.
- `--once` — один сбор + отправка и выход.
- По умолчанию — бесконечный цикл с интервалом `SYNC_INTERVAL_SECONDS`.

## Планировщик задач (вариант с --once)

1. **Планировщик задач** → «Создать задачу».
2. Триггер: каждые 5 минут.
3. Действие: программа → `python.exe`, аргументы:
   `"C:\path\to\agents\windows\screen_time_agent.py" --once`.

## Поведение

- **Простой:** если не трогали ПК дольше `IDLE_THRESHOLD_SECONDS`,
  время в интервал не засчитывается; меньший idle вычитается.
- **Офлайн-очередь:** при недоступности сервера отчёт ложится в
  `queue.json` и автоматически отправляется при следующей
  синхронизации (сначала очередь, потом текущий снимок).
- **Смена дня:** после полуночи накопитель `state.json` начинается
  заново.
- Ошибки одного цикла не роняют агент: он пишет сообщение и живёт дальше.

## Проверка

1. Запустите `python screen_time_agent.py --dry-run` — печатается JSON
   вида `{"collected_at": "...", "date": "...", "total_screen_time_seconds": N, "apps": [...]}`.
2. Запустите `--once` с рабочим `.env` — в консоли `synced: ...s, queue=0`.
3. Откройте Mini App → «Прогресс» → Screen Time: появился снимок с
   платформой `windows`.
