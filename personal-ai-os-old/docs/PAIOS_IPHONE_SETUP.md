# PAIOS на iPhone — 3 ярлыка (iOS 17/18)

> Почему вручную: iOS принимает только **подписанные** `.shortcut`-файлы (magic `AEA1`).
> Сгенерированные на Windows plist'ы (`bplist00` в base64) iPhone отклоняет
> («not a valid unsigned shortcut»). Подпись возможна только на macOS
> (`shortcuts sign`), поэтому ярлыки собираются в приложении Shortcuts.
> Сервер сведён к одному запросу `POST /api/v1/captures/quick`, поэтому Capture
> состоит из ~10 действий, а не из 28.

## 0. Один раз: токен в iCloud Drive

Ярлыки читают токен из файла `iCloud Drive/Shortcuts/device_token.txt`
(значение — строка токена из `D:\Hybrid Agent\personal-ai-os\device_token.txt`,
без пробелов и переводов строк). Токен нигде не хардкодится и не показывается.

Как создать файл на iPhone: в приложении Shortcuts → новый ярлык из одного
действия **Text** (вставь токен) → **Save File** с именем `device_token.txt`,
Destination `iCloud Drive/Shortcuts`, Ask Where `Off` → запустить один раз.
На Windows то же самое: положить файл в папку iCloud Drive `\Shortcuts\`.
При ротации токена достаточно заменить содержимое этого файла — ярлыки править не нужно.

Базовый URL: `https://89-168-122-242.sslip.io`
Заголовок авторизации: `Authorization` = `Bearer [DeviceToken]`
(во всех ярлыках после чтения файла применяй к тексту **Trim Whitespace**,
чтобы случайный перевод строки в конце файла не попал в заголовок).

---

## 1. Ярлык «PAIOS Capture» (Action Button)

Меню: **Voice** / **Text**. Сохраняет оригинал в `Shortcuts/PAIOS_Outbox/` до сети,
затем шлёт один `POST /api/v1/captures/quick`.

| # | Действие | Настройки |
|---|---|---|
| 1 | **Choose from Menu** | Пункты: `Voice`, `Text` |
| 2 | Voice → **Record Audio** | Quality: `High`, остановка вручную. Оригинал не подменять транскрипцией |
| 3 | Text → **Ask for Input** | Type: `Text`, Allow Multiple Lines → `TextContent` |
| 4 | **Generate UUID** | → `UUID` |
| 5 | **Current Date** → **Format Date** | ISO 8601 → `CapturedAt` |
| 6 | **Save File** | Voice: `[Recorded Audio]` как `[UUID].m4a`; Text: `[TextContent]` как `[UUID].txt`. Destination `iCloud Drive/Shortcuts/PAIOS_Outbox`, Ask Where `Off`. Результат → `LocalCopy` |
| 7 | **Get Text from File** | `iCloud Drive/Shortcuts/device_token.txt` → **Trim Whitespace** → `DeviceToken` |
| 8 | **Get Contents of URL** | **Голос (Voice):** POST `https://89-168-122-242.sslip.io/api/v1/captures/quick`; Headers: `Authorization` = `Bearer [DeviceToken]`, `X-Client-UUID` = `[UUID]`, `X-Captured-At` = `[CapturedAt]`; **Request Body: File** = `[Recorded Audio]` (Content-Type не задавать вручную).<br>**Текст (Text):** тот же URL, метод `POST`, Header только `Authorization`; Request Body: `Form`: `client_uuid` = `[UUID]`, `captured_at` = `[CapturedAt]`, `text` = `[TextContent]`.<br>Результат → `RegResult` |
| 9 | **Get Dictionary Value** | key `uuid` in `[RegResult]` → `SentUUID` |
| 10 | **If** `[SentUUID]` `has any value` | ├ **Delete File** `[LocalCopy]`<br>└ **Show Notification**: `PAIOS Capture` / `✅ Захват отправлен: [SentUUID]` |
| 11 | **Otherwise** | └ **Show Notification**: `PAIOS Capture` / `📦 Нет связи — сохранено локально, отправит PAIOS Sync` |
| 12 | **End If** | |

Если запрос упал из-за сети/сервера, Shortcuts покажет ошибку и остановится —
это нормально: файл в `PAIOS_Outbox` уже сохранён (шаг 6) и остаётся нетронутым
до успешной отправки ярлыком `PAIOS Sync`.

Ответ сервера: `{"id", "uuid", "status", "source", "is_new", "requeued"}`;
`status` = `pending` (текст) или `uploaded` (голос) сразу после приёма.
Дальше воркер сам делает транскрипцию, извлечение задачи/карточки и уведомление в Telegram.

---

## 2. Ярлык «PAIOS Sync» (досылка офлайн-очереди)

| # | Действие | Настройки |
|---|---|---|
| 1 | **Get Text from File** | `iCloud Drive/Shortcuts/device_token.txt` → Trim Whitespace → `DeviceToken` |
| 2 | **Get Files** | Folder `iCloud Drive/Shortcuts/PAIOS_Outbox` → `Files` |
| 3 | **Repeat with Each** | Item: `File` из `Files` |
| 4 | ↳ **Get Name** | `[File]` → `FileName` |
| 5 | ↳ **Split Text** | `[FileName]` by `.` → Item at Index `1` → `FileUUID` |
| 6 | ↳ **If** `[FileName]` `contains` `.m4a` | **Get Contents of URL**: POST `.../captures/quick`, Headers: `Authorization: Bearer [DeviceToken]`, `X-Client-UUID` = `[FileUUID]`; **Request Body: File** = `[File]` (Content-Type не задавать вручную; сервер принимает `audio/*` и `application/octet-stream`) |
| 7 | ↳ **Otherwise** | **Get Text from File** `[File]` → `StoredText`; **Get Contents of URL**: POST `.../captures/quick`, тот же заголовок, Form: `client_uuid` = `[FileUUID]`, `text` = `[StoredText]` |
| 8 | ↳ **End If** | |
| 9 | ↳ **Delete File** | `[File]` (только после успешного ответа сервера — при ошибке Shortcuts остановится и файл останется) |
| 10 | **End Repeat** | |
| 11 | **Show Notification** | `PAIOS Sync` / `Очередь отправлена` |

Идемпотентность: `client_uuid` берётся из имени файла (UUID, выданный Capture),
поэтому повторная отправка того же файла не создаёт дубль:
- `completed` → сервер возвращает захват как есть, файл удаляется;
- `pending`/`uploaded`/`failed`/`review` → захват переставляется в очередь;
- `transcribing`/`extracting`/`validating`/`creating` → сервер не трогает, возвращает как есть.

Для файлов, попавших в Outbox без Capture (например, текстовый `.txt` создан
вручную), `captured_at` не передаётся — сервер подставит время приёма.

---

## 3. Ярлык «PAIOS Archive» (снимок захватов в iCloud)

| # | Действие | Настройки |
|---|---|---|
| 1 | **Get Text from File** | `device_token.txt` → Trim Whitespace → `DeviceToken` |
| 2 | **Get Contents of URL** | GET `https://89-168-122-242.sslip.io/api/v1/captures?limit=100`; Header `Authorization: Bearer [DeviceToken]` → `ArchiveResult` |
| 3 | **Save File** | File: `[ArchiveResult]`, Name: `captures-[Current Date].json`, Destination `iCloud Drive/Shortcuts/PAIOS_Archive`, Ask Where `Off` |
| 4 | **Show Notification** | `PAIOS Archive` / `Снимок сохранён` |

Это последние 100 захватов в JSON. Полный архив с аудио и SHA-256 — серверный
бэкап (`python -m app.cli backup --create`).

---

## 4. Автоматизации и Action Button

| Триггер | Действие | Примечание |
|---|---|---|
| Charger → Is Connected | Run `PAIOS Sync` | Ask Before Running = Off |
| Wi-Fi → Joins `<домашняя сеть>` | Run `PAIOS Sync` | Ask Before Running = Off |
| (опц.) Airplane Mode → Off | Run `PAIOS Sync` | |
| (опц.) 22:00 ежедневно | `PAIOS Sync`, по воскресеньям `PAIOS Archive` | |

Action Button: Настройки → Кнопка «Действие» → Shortcut → `PAIOS Capture`.

---

## 5. Проверка

1. Action Button → `Voice` → скажи «Купить батарейки завтра» → стоп.
2. Ожидается уведомление `PAIOS Capture — ✅ Захват отправлен: <uuid>`.
3. В Telegram `@dimo4ka_polka_bot` — «Захват обработан», в приложении задача.
4. Офлайн-тест: авиарежим → Action Button → голос → ошибка сети; в
   `iCloud Drive/Shortcuts/PAIOS_Outbox/` лежит `<uuid>.m4a`; выключи авиарежим →
   запусти `PAIOS Sync` → файл исчез, пришло уведомление о захвате.
5. Если 401 — проверь содержимое `device_token.txt` (токен без кавычек/пробелов)
   и что после чтения применён Trim Whitespace.
6. Если голос пишет «Нет связи» и в логе сервера
   `422 ... 'file' ... Expected UploadFile, received: <class 'str'>` с текстом
   вида `Audio Recording 2026-...` — значит поле Form `file` в ярлыке имеет тип
   **Text** и отправляет имя записи вместо байтов. Для голоса используй
   `Request Body: File` с заголовками `X-Client-UUID`/`X-Captured-At` (как в
   таблице выше), а не Form-поле `file`. Файлы, уже сохранённые в
   `PAIOS_Outbox`, не потеряны — `PAIOS Sync` отправит их после исправления.
7. Подтверждение «удалить 1 файл?» при каждом запуске ярлыка: открой действие
   **Delete File(s)** → раскрой параметры действия (стрелка/шеврон) → выключи
   **Confirm Before Deleting** (подтверждать перед удалением).
   Если в твоей версии iOS такого переключателя нет — замени удаление на
   **Move File** в `iCloud Drive/Shortcuts/PAIOS_Sent/`: перенос не спрашивает
   подтверждения и убирает файл из `PAIOS_Outbox`; папку `PAIOS_Sent` можно
   периодически чистить вручную.
8. `captured_at` = `00:00:00` (только дата): в действии **Format Date** выбери
   ISO 8601 с временем (не Date Only). Сервер дополнительно сам подставляет
   время приёма, если пришла дата без времени или полночь.
9. MIME: сервер принимает любой `audio/*` (включая `audio/vnd.wave`,
   `audio/x-m4a`) и `application/octet-stream` → `audio/mp4`. 415 возможен
   только для не-аудио типа; реальный `Content-Type` пишется в лог.
