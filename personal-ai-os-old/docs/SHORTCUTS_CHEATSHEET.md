# PAIOS Shortcuts — Чит-лист (только действия)

> **Устарело (v0.2, двухшаговый API register + PUT original).**
> Актуальная инструкция: [`PAIOS_IPHONE_SETUP.md`](PAIOS_IPHONE_SETUP.md) — ярлык Capture
> собирается из 9 действий и шлёт один `POST /api/v1/captures/quick`.

> Скопируй в заметки на iPhone. Каждая строка = одно действие в Shortcuts. Не пропускай порядок.

---

## 🎯 PAIOS Capture (назначить на Action Button)

| # | Действие в Shortcuts | Параметры |
|---|---------------------|-----------|
| 1 | **Ask for Input** | Prompt: `Голос или текст?` • Type: `Menu` • Options: `🎙 Голос`, `📝 Текст` → Variable: `CaptureMode` |
| 2 | **If** | `CaptureMode` **is** `🎙 Голос` |
| 3 | → **Record Audio** | Quality: `High` • Stop: `Manual` → Variable: `AudioFile` |
| 4 | → **Set Variable** | Name: `Source` • Value: `voice` |
| 5 | → **Set Variable** | Name: `TextContent` • Value: *(пусто)* |
| 6 | **Else If** | `CaptureMode` **is** `📝 Текст` |
| 7 | → **Ask for Input** | Prompt: `Введи текст захвата` • Type: `Text` (Multiple Lines) → Variable: `TextContent` |
| 8 | → **Set Variable** | Name: `Source` • Value: `text` |
| 9 | → **Set Variable** | Name: `AudioFile` • Value: *(пусто)* |
| 10 | **End If** | |
| 11 | **Get Current Date** | Format: `ISO 8601` → Variable: `CapturedAt` |
| 12 | **Generate UUID** | → Variable: `CaptureUUID` |
| 13 | **If** | `Source` **is** `voice` |
| 14 | → **Get File Size** | of `AudioFile` → Variable: `FileSize` |
| 15 | → **Get Details of File** | `AudioFile` • Detail: `Duration` → Variable: `Duration` |
| 16 | **Else** | |
| 17 | → **Set Variable** | Name: `FileSize` • Value: `0` |
| 18 | → **Set Variable** | Name: `Duration` • Value: `0` |
| 19 | **End If** | |
| 20 | **Get Text from File** | `device_token.txt` (iCloud Drive/Shortcuts) → Variable: `DeviceToken` |
| 21 | **Get Contents of URL** | **POST** `https://89-168-122-242.sslip.io/api/v1/captures/register` |
| | Headers: | `Authorization: Bearer [DeviceToken]` • `Content-Type: multipart/form-data` |
| | Form Data: | `uuid=[CaptureUUID]` `source=[Source]` `captured_at=[CapturedAt]` `original_filename=[If voice: "capture_[CaptureUUID].m4a" else ""]` `text_content=[TextContent]` `mime_type=[If voice: "audio/mp4" else ""]` `duration_seconds=[Duration]` |
| | → Variable: `RegResult` | |
| 22 | **Get Dictionary Value** | Key: `uuid` from `RegResult` → Variable: `RegisteredUUID` |
| 23 | **Show Notification** | Title: `PAIOS Capture` • Body: `✅ Захват зарегистрирован: [RegisteredUUID][:8]` |
| 24 | **If** | `Source` **is** `voice` |
| 25 | → **Save File** | File: `AudioFile` • Name: `[CaptureUUID].m4a` • Location: `Shortcuts/PAIOS_Captures/` • Ask Where: `Off` |
| 26 | → **Get Contents of URL** | **PUT** `https://89-168-122-242.sslip.io/api/v1/captures/[CaptureUUID]/original` |
| | Headers: | `Authorization: Bearer [DeviceToken]` • `Content-Type: audio/mp4` |
| | Request Body: | `AudioFile` (File) |
| | → Show Notification | `✅ Аудио загружено: [FileSize] KB` |
| 27 | **End If** | |
| 28 | **Show Notification** | Title: `PAIOS Capture` • Body: `Захват отправлен на обработку` |

---

## 🔄 PAIOS Sync (виджет / Siri / Автоматизации)

| # | Действие | Параметры |
|---|----------|-----------|
| 1 | **Get Text from File** | `device_token.txt` → `DeviceToken` |
| 2 | **Get Contents of URL** | **GET** `https://89-168-122-242.sslip.io/api/v1/captures/pending/count` • Headers: `Authorization: Bearer [DeviceToken]` → `CountResult` |
| 3 | **Get Dictionary Value** | Key: `pending` from `CountResult` → `PendingCount` |
| 4 | **If** | `PendingCount` **is greater than** `0` |
| 5 | → **Show Alert** | Title: `PAIOS Sync` • Message: `Найдено [PendingCount] захватов. Синхронизировать?` • Buttons: `Синхронизировать`, `Отмена` → `UserChoice` |
| 6 | → **If** | `UserChoice` **is** `Синхронизировать` |
| 7 | →→ **Set Variable** | Name: `AllCaptures` • Value: `[]` (пустой список) |
| 8 | →→ **Repeat with Each** | Items: `pending`, `uploaded`, `failed` • Current Item: `Status` |
| 9 | →→→ **Get Contents of URL** | **GET** `https://89-168-122-242.sslip.io/api/v1/captures?status=[Status]&limit=50` • Headers: `Authorization: Bearer [DeviceToken]` → `PageResult` |
| 10 | →→→ **Get Dictionary Value** | Key: `captures` from `PageResult` → `PageCaptures` |
| 11 | →→→ **Add to Variable** | `PageCaptures` to `AllCaptures` |
| 12 | →→ **End Repeat** | |
| 13 | →→ **Repeat with Each** | Items: `AllCaptures` • Current Item: `Capture` |
| 14 | →→→ **If** | `Capture[source]` **is** `voice` **AND** (`Capture[status]` **is** `pending` **OR** `Capture[status]` **is** `uploaded`) |
| 15 | →→→→ **Get File** | `PAIOS_Captures/[Capture[uuid]].m4a` → `LocalAudio` |
| 16 | →→→→ **If** | `LocalAudio` **Exists** |
| 17 | →→→→→ **Get Contents of URL** | **PUT** `https://89-168-122-242.sslip.io/api/v1/captures/[Capture[uuid]]/original` • Headers: `Authorization: Bearer [DeviceToken]` `Content-Type: audio/mp4` • Body: `LocalAudio` |
| 18 | →→→→→ **Show Notification** | `✅ Загружено: [Capture[uuid]][:8]` |
| 19 | →→→→ **Else** | |
| 20 | →→→→→ **Show Notification** | `⚠️ Файл не найден: [Capture[uuid]][:8]` |
| 21 | →→→→ **End If** | |
| 22 | →→→ **End If** | |
| 23 | →→→ **If** | `Capture[status]` **is** `failed` **OR** `Capture[status]` **is** `review` |
| 24 | →→→→ **Get Contents of URL** | **POST** `https://89-168-122-242.sslip.io/api/v1/captures/[Capture[uuid]]/retry` • Headers: `Authorization: Bearer [DeviceToken]` |
| 25 | →→→→ **Show Notification** | `🔄 Повторная обработка: [Capture[uuid]][:8]` |
| 26 | →→→ **End If** | |
| 27 | →→ **End Repeat** | |
| 28 | →→ **Show Notification** | `✅ Синхронизация завершена` |
| 29 | → **End If** | |
| 30 | **End If** | |
| 31 | **Show Notification** | `Нет незагруженных захватов` (в Else ветке после шага 4) |

---

## 📦 PAIOS Archive (раз в месяц / вручную)

| # | Действие | Параметры |
|---|----------|-----------|
| 1 | **Get Text from File** | `device_token.txt` → `DeviceToken` |
| 2 | **Set Variable** | `AllCaptures` = `[]` • `Offset` = `0` |
| 3 | **Repeat** | 10 times (макс 1000) |
| 4 | → **Get Contents of URL** | **GET** `https://89-168-122-242.sslip.io/api/v1/captures?limit=100&offset=[Offset]` • Headers: `Authorization: Bearer [DeviceToken]` → `PageResult` |
| 5 | → **Get Dictionary Value** | Key: `captures` from `PageResult` → `PageCaptures` |
| 6 | → **If** | `PageCaptures` **Count** = `0` → **Stop Repeat** |
| 7 | → **Add to Variable** | `PageCaptures` to `AllCaptures` |
| 8 | → **Calculate** | `Offset` + `100` → `Offset` |
| 9 | **End Repeat** | |
| 10 | **Get Current Date** | Format: `Custom` → `yyyy-MM` → `ArchiveMonth` |
| 11 | **Create Folder** | `PAIOS_Archive/[ArchiveMonth]` • Location: `iCloud Drive/Shortcuts` |
| 12 | **Repeat with Each** | Items: `AllCaptures` • Current Item: `Capture` |
| 13 | → **Create File** | Name: `[Capture[uuid]].json` • Content: `Capture` (as JSON) • Location: `PAIOS_Archive/[ArchiveMonth]/` |
| 14 | **End Repeat** | |
| 15 | **Get Files in Folder** | `PAIOS_Captures/` → `OldFiles` |
| 16 | **Repeat with Each** | Items: `OldFiles` • Current Item: `File` |
| 17 | → **Get File Details** | `File` • Detail: `Creation Date` → `FileDate` |
| 18 | → **If** | `FileDate` **older than** `30 days ago` |
| 19 | →→ **Delete File** | `File` |
| 20 | → **End If** | |
| 21 | **End Repeat** | |
| 22 | **Show Notification** | `📦 Архив: PAIOS_Archive/[ArchiveMonth] ([AllCaptures] записей, метаданные)` |

---

## ⚡ Быстрые настройки автоматизаций (Shortcuts → Automation)

| Триггер | Ярлык | Условие |
|---------|-------|---------|
| When I join Wi-Fi: **Home/Work** | PAIOS Sync | — |
| When iPhone connected to power | PAIOS Sync | Time: 22:00–06:00 • Focus: Sleep |
| When Airplane Mode turned Off | PAIOS Sync | — |
| Time of Day: 07:00 Daily | PAIOS Sync | — |
| Time of Day: 03:00, 1st of month | PAIOS Archive | — |

---

## 🔐 Токен (сделай **один раз**)

1. На сервере: `python -m app.cli devices --create --name "iPhone 15 Pro Max"`
2. Скопируй **Token** (длинная строка)
3. На iPhone: Shortcuts → iCloud Drive → Shortcuts → **Create File** → `device_token.txt` → вставь токен

---

## ✅ Проверка (после настройки)

1. Нажми **Action Button** → выбери «📝 Текст» → напиши «Купить хлеб» → дождись уведомления
2. Открой Telegram → должен прийти бот с кнопкой «✅ Задача создана»
3. Нажми виджет **PAIOS Sync** → должен синхронизировать
4. На сервере: `python -m app.cli backup --create` → бэкап с аудио создастся