# Windows 11 Screen Time агент

Единый Python-скрипт: собирает время переднего окна (с учётом idle),
копит дневной итог и отправляет чистый JSON в
`POST /api/v1/screen-time/reports` (Bearer device token), а при
недоступности сервера копит отчёты в офлайн-очередь `queue.json`.

- Запуск и настройка: см. [docs/WINDOWS_AGENT.md](../../docs/WINDOWS_AGENT.md).
- Настройки — только в локальном `.env` (образец: `.env.example`).
- `agent_logic.py` — чистая логика (агрегация, idle, очередь), покрыта
  pytest из `backend/tests/test_windows_agent.py`.
