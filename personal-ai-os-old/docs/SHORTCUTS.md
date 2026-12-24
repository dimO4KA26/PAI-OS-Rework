# iPhone Quick Capture - Apple Shortcuts

> **Устарело (v0.2, двухшаговый API register + PUT original).**
> Актуальная инструкция: [`PAIOS_IPHONE_SETUP.md`](PAIOS_IPHONE_SETUP.md) — 3 ярлыка
> по одному запросу `POST /api/v1/captures/quick`. Файлы `PAIOS_*.shortcut` в корне
> репозитория — неподписанные plist'ы, iOS их не импортирует (см. `.gitignore`).

This document describes three Apple Shortcuts for iPhone 15 Pro Max Quick Capture integration with Personal AI OS.

**Last audited**: 2025-12-19 against backend implementation (`app/api/captures.py`, `app/services/capture_processing.py`, `app/services/backup.py`, `app/cli.py`)

---

## Prerequisites

1. **Server URL**: `https://89-168-122-242.sslip.io` (your Oracle Cloud deployment)
2. **Device Token**: Generated via CLI `python -m app.cli devices --create --name "iPhone 15 Pro Max"` or API `POST /api/v1/captures/devices` (requires Telegram WebApp auth)
3. **iOS Version**: iOS 17+ (for Action Button assignment)
4. **Shortcuts App**: Latest version
5. **iCloud Drive**: Enabled for Shortcuts folder sync

---

## Critical Implementation Notes

### API Authentication
- **All capture endpoints** use `Authorization: Bearer <device_token>` header
- **Device management endpoints** (`/devices*`) use Telegram WebApp auth (different token)
- Device tokens are hashed with SHA-256 on server; only prefix (8 chars) is stored

### Status Flow
```
voice:     PENDING → (upload) → UPLOADED → TRANSCRIBING → EXTRACTING → VALIDATING → CREATING → COMPLETED
text:      PENDING → (register with text) → EXTRACTING → VALIDATING → CREATING → COMPLETED
failure:   PENDING (retry) or FAILED (max retries exceeded)
retry:     FAILED/REVIEW → PENDING → (re-process)
```

### Idempotency
- Capture registration is **idempotent by UUID** — safe to retry registration
- Duplicate audio detection by SHA-256 on upload

---

## 1. PAIOS Capture — Record Voice or Text

**Trigger**: Action Button (single press) or Shortcuts widget

### Actions Sequence

```
1. Ask for Input
   ▸ Prompt: "Голос или текст?"
   ▸ Type: Menu
   ▸ Options: "🎙 Голос", "📝 Текст"
   ▸ Variable: CaptureMode

2. If CaptureMode = "🎙 Голос"
   ▸ Record Audio
     ▸ Quality: High (M4A/AAC, 44.1kHz)
     ▸ Stop: Manual (tap to stop)
   ▸ Set Variable: AudioFile
   ▸ Set Variable: Source = "voice"
   ▸ Set Variable: TextContent = ""

3. If CaptureMode = "📝 Текст"
   ▸ Ask for Input
     ▸ Prompt: "Введи текст захвата"
     ▸ Type: Text (multiple lines)
     ▸ Variable: TextContent
   ▸ Set Variable: Source = "text"
   ▸ Set Variable: AudioFile = "" (empty)

4. Get Current Date
   ▸ Format: ISO 8601 (YYYY-MM-DDTHH:mm:ssZ)
   ▸ Variable: CapturedAt

5. Generate UUID
   ▸ Generate UUID (native Shortcuts action — no JavaScript needed)
   ▸ Variable: CaptureUUID

6. Get File Size (if voice)
   ▸ If Source = "voice"
     ▸ Get File Size of AudioFile
     ▸ Variable: FileSize
   ▸ Else
     ▸ Set Variable: FileSize = 0

7. Get Duration (if voice)
   ▸ If Source = "voice"
     ▸ Get Details of AudioFile → Duration
     ▸ Variable: Duration (in seconds)
   ▸ Else
     ▸ Set Variable: Duration = 0

8. Get Device Token
   ▸ Get Text from File "device_token.txt" (in Shortcuts iCloud folder)
   ▸ Variable: DeviceToken

9. Register Capture (POST /api/v1/captures/register)
   ▸ Get Contents of URL
     ▸ URL: https://89-168-122-242.sslip.io/api/v1/captures/register
     ▸ Method: POST
     ▸ Headers:
       - Authorization: Bearer [DeviceToken]
       - Content-Type: multipart/form-data
     ▸ Form Data (all as form fields, NOT JSON):
       - uuid: [CaptureUUID]
       - source: [Source]
       - captured_at: [CapturedAt]
       - original_filename: [If voice: "capture_[CaptureUUID].m4a" else ""]
       - text_content: [TextContent] (required for text captures)
       - mime_type: [If voice: "audio/mp4" else ""]
       - duration_seconds: [Duration]
   ▸ Get Dictionary Value from JSON Result → "uuid" (verify registration)
   ▸ Show Notification: "✅ Захват зарегистрирован: [CaptureUUID[:8]]"

10. If Source = "voice"
    ▸ Save Audio Locally (for offline retry)
      ▸ Save File
        ▸ File: [AudioFile]
        ▸ Name: [CaptureUUID].m4a
        ▸ Location: Shortcuts iCloud Folder/PAIOS_Captures/
    ▸ Upload Original (PUT /api/v1/captures/{uuid}/original)
      ▸ Get Contents of URL
        ▸ URL: https://89-168-122-242.sslip.io/api/v1/captures/[CaptureUUID]/original
        ▸ Method: PUT
        ▸ Headers:
          - Authorization: Bearer [DeviceToken]
          - Content-Type: audio/mp4
        ▸ Request Body: [AudioFile] (binary — Shortcuts sends file directly)
      ▸ Show Notification: "✅ Аудио загружено ([FileSize] KB)"

11. Show Notification
    ▸ Title: "PAIOS Capture"
    ▸ Body: "Захват отправлен на обработку"
```

### Key Corrections from Audit

| Documentation Said | Actual Implementation |
|-------------------|----------------------|
| `Run Script (JavaScript)` for UUID | Use native **Generate UUID** action |
| `Get Audio Duration` action | Use **Get Details of File → Duration** |
| `device_token` in form data | **Not needed** — auth is via Authorization header only |
| `Content-Type: multipart/form-data` with form fields | **Correct** — endpoint uses `Form(...)` parameters |
| No local file save before upload | **Added** — save to `PAIOS_Captures/` for offline retry |

---

## 2. PAIOS Sync — Manual Sync & Retry

**Trigger**: Shortcuts widget, Siri, or Automation

### Actions Sequence

```
1. Get Device Token
   ▸ Get Text from File "device_token.txt"
   ▸ Variable: DeviceToken

2. Get Pending Count (GET /api/v1/captures/pending/count)
   ▸ Get Contents of URL
     ▸ URL: https://89-168-122-242.sslip.io/api/v1/captures/pending/count
     ▸ Method: GET
     ▸ Headers:
       - Authorization: Bearer [DeviceToken]
   ▸ Get Dictionary Value → "pending" → Variable: PendingCount

3. If PendingCount > 0
   ▸ Show Alert
     ▸ Title: "PAIOS Sync"
     ▸ Message: "Найдено [PendingCount] незагруженных захватов. Синхронизировать?"
     ▸ Buttons: "Синхронизировать", "Отмена"
     ▸ Variable: UserChoice

4. If UserChoice = "Синхронизировать"
   ▸ Get Captures for Each Status (3 separate requests — API supports single status only)
     ▸ Repeat with Each in ["pending", "uploaded", "failed"]
       ▸ Get Contents of URL
         ▸ URL: https://89-168-122-242.sslip.io/api/v1/captures?status=[Current Item]&limit=50
         ▸ Method: GET
         ▸ Headers: Authorization: Bearer [DeviceToken]
       ▸ Get Dictionary Value → "captures" → Append to Variable: CapturesList

   ▸ Repeat with Each Item in CapturesList
     ▸ Current Item: Capture
     
     ▸ If Capture.source = "voice" AND (Capture.status = "pending" OR Capture.status = "uploaded")
       ▸ Get Local File
         ▸ Get File "PAIOS_Captures/[Capture.uuid].m4a"
         ▸ Variable: LocalAudio
       
       ▸ If LocalAudio exists
         ▸ Upload Original (PUT /api/v1/captures/{uuid}/original)
           ▸ Get Contents of URL
             ▸ URL: https://89-168-122-242.sslip.io/api/v1/captures/[Capture.uuid]/original
             ▸ Method: PUT
             ▸ Headers:
               - Authorization: Bearer [DeviceToken]
               - Content-Type: audio/mp4
             ▸ Request Body: [LocalAudio]
           ▸ Show Notification: "✅ Загружено: [Capture.uuid[:8]]"
       ▸ Else
         ▸ Show Notification: "⚠️ Файл не найден локально: [Capture.uuid[:8]] — не могу загрузить"

     ▸ If Capture.status = "failed" OR Capture.status = "review"
       ▸ Retry (POST /api/v1/captures/{uuid}/retry)
         ▸ Get Contents of URL
           ▸ URL: https://89-168-122-242.sslip.io/api/v1/captures/[Capture.uuid]/retry
           ▸ Method: POST
           ▸ Headers:
             - Authorization: Bearer [DeviceToken]
         ▸ Show Notification: "🔄 Повторная обработка: [Capture.uuid[:8]]"

5. Show Result
   ▸ "✅ Синхронизация завершена. Обработано: [Count] захватов"
```

### Key Corrections from Audit

| Documentation Said | Actual Implementation |
|-------------------|----------------------|
| Single request with `status=pending&status=uploaded&status=failed` | **API accepts single status only** — need 3 requests |
| Response is direct array | **Response is `{"captures": [...], "limit": 50, "offset": 0}`** |
| Retry works for any status | **Retry only allowed for `failed` or `review`** status |
| No local file check | **Added** — verify local file exists before upload |

---

## 3. PAIOS Archive — Local Backup & Cleanup

**Trigger**: Monthly automation (1st of month) or manual

### Actions Sequence

```
1. Get Device Token
   ▸ Get Text from File "device_token.txt"
   ▸ Variable: DeviceToken

2. List All Captures (paginated — API max limit=100)
   ▸ Set Variable: AllCaptures = [] (empty list)
   ▸ Set Variable: Offset = 0
   ▸ Repeat 10 times (max 1000 captures)
     ▸ Get Contents of URL
       ▸ URL: https://89-168-122-242.sslip.io/api/v1/captures?limit=100&offset=[Offset]
       ▸ Method: GET
       ▸ Headers: Authorization: Bearer [DeviceToken]
     ▸ Get Dictionary Value → "captures" → Variable: PageCaptures
     ▸ If PageCaptures count = 0 → Stop Repeat
     ▸ Append PageCaptures to AllCaptures
     ▸ Calculate Offset = Offset + 100

3. Create Archive Folder
   ▸ Get Current Date → Format: YYYY-MM
   ▸ Create Folder: "PAIOS_Archive/YYYY-MM" (in iCloud Drive/Shortcuts)

4. Repeat with Each Item in AllCaptures
   ▸ Current Item: Capture
   
   ▸ Save Metadata JSON
     ▸ Create File
       ▸ Name: "[Capture.uuid].json"
       ▸ Content: [Capture] (as JSON — use Get Dictionary Value to build)
       ▸ Location: "PAIOS_Archive/YYYY-MM/"

   ▸ If Capture.source = "voice" AND Capture.original_filename
     ▸ Note: Server does NOT expose direct download endpoint for original audio
     ▸ For full audio backup, use server-side CLI: `python -m app.cli backup --create`
     ▸ This shortcut saves metadata only

5. Cleanup Old Local Files (optional, recommended)
   ▸ Get Files in "PAIOS_Captures/"
   ▸ Repeat with Each File
     ▸ Get File Details → Creation Date
     ▸ If older than 30 days
       ▸ Delete File (keep only last 30 days locally)
       ▸ Note: Server retains originals permanently — this only cleans local cache

6. Show Result
   ▸ "📦 Архив создан: PAIOS_Archive/[YYYY-MM] ([Count] записей, метаданные)"
```

### Key Corrections from Audit

| Documentation Said | Actual Implementation |
|-------------------|----------------------|
| `limit=1000` | **API max limit=100** — must paginate |
| "Download original via signed URL" | **No download endpoint exists** — audio only in server backup |
| Save metadata only | **Correct** — but clarify server backup includes audio |

---

## iOS Automations (Set up in Shortcuts App → Automation)

### 1. Wi-Fi Connected (Sync on Network)
```
Trigger: "When I join Wi-Fi network" → [Your Home/Work Wi-Fi]
Action: Run Shortcut "PAIOS Sync"
```
*Note: Shortcuts cannot run truly in background. This runs when you unlock phone after Wi-Fi connects.*

### 2. Charger Connected (Nightly Sync)
```
Trigger: "When iPhone is connected to power"
Time: 22:00–06:00 (add "Sleep Focus" condition)
Action: Run Shortcut "PAIOS Sync"
```

### 3. Airplane Mode Off (Post-Flight Sync)
```
Trigger: "When Airplane Mode is turned Off"
Action: Run Shortcut "PAIOS Sync"
```

### 4. Time of Day (Daily Morning Sync)
```
Trigger: "Time of Day" → 07:00 (Morning)
Repeat: Daily
Action: Run Shortcut "PAIOS Sync"
```

### 5. Monthly Archive
```
Trigger: "Time of Day" → 03:00 on 1st of month
Action: Run Shortcut "PAIOS Archive"
```

---

## Device Token Setup

### Option 1: Via CLI (Recommended — Server Side)
```bash
# SSH to server, then:
cd /path/to/personal-ai-os
python -m app.cli devices --create --name "iPhone 15 Pro Max"
# Optionally provide your own token:
# python -m app.cli devices --create --name "iPhone 15 Pro Max" --token "your-256-bit-token"
```
Output includes `Token: <token>` — **save it immediately, won't be shown again**.

### Option 2: Via API (Requires Telegram WebApp Auth)
```bash
curl -X POST https://89-168-122-242.sslip.io/api/v1/captures/devices \
  -H "Authorization: Bearer <telegram_webapp_initData_token>" \
  -H "Content-Type: application/json" \
  -d '{"name": "iPhone 15 Pro Max"}'
```
Response includes `token` — **save it immediately, won't be shown again**.

### Store Token in Shortcuts
1. Open Shortcuts app
2. Create file `device_token.txt` in Shortcuts iCloud folder (or use "Create File" action)
3. Paste the token as plain text
4. All three shortcuts read from this file via "Get Text from File"

---

## Local Storage Structure (iPhone)

```
Shortcuts iCloud Folder/
├── device_token.txt           # Bearer token (keep secret!)
├── PAIOS_Captures/            # Local audio cache (voice captures) — for offline retry
│   ├── uuid1.m4a
│   ├── uuid2.m4a
│   └── ...
└── PAIOS_Archive/             # Monthly JSON metadata archives
    ├── 2025-01/
    │   ├── uuid1.json
    │   └── uuid2.json
    └── 2025-02/
        └── ...
```

---

## SHA256 Integrity Verification

**Client-side (Shortcut):**
- Shortcuts has **no native SHA-256 action**
- Server computes and verifies SHA-256 on upload automatically
- Duplicate detection by SHA-256 happens server-side
- *Optional*: Use "Run JavaScript on Web Page" with a dummy page if you need client hash

**Server-side:** Automatically verified on upload. Duplicate detection by SHA-256.

---

## Troubleshooting

| Issue | Solution |
|-------|----------|
| "401 Unauthorized" | Check token in `device_token.txt`, ensure device not revoked (`python -m app.cli devices --list`) |
| "413 Payload Too Large" | Audio > 25MB (default) — compress or increase `CAPTURE_MAX_UPLOAD_MB` in server config |
| "Capture already exists" | UUID collision — shortcut generates v4 UUID, extremely unlikely |
| File not found on sync | Local file deleted — server keeps original, re-download via server backup or Mini App |
| Sync doesn't run in background | iOS limitation — use Manual Sync shortcut or open app |
| "415 Unsupported Media Type" | Audio format not in allowed: m4a, mp4, aac, mp3, wav, ogg, webm, flac |
| "409 Conflict" on upload | Capture already processed (status not pending/uploaded) |
| Text capture fails | `text_content` required for `source=text` in register call |

---

## Security Notes

- **Token is 256-bit** — treat like a password
- **Shortcuts are not encrypted** — anyone with phone access can read `device_token.txt`
- **Use Face ID/Touch ID** on Shortcuts app (iOS 17+)
- **Revoke token** immediately if compromised: `python -m app.cli devices --revoke <device_id>`
- **HTTPS only** — all API calls use TLS 1.2+
- **Token never logged** — only 8-char prefix stored in DB

---

## Testing Checklist

- [ ] Action Button triggers PAIOS Capture
- [ ] Voice capture → registers → uploads → transcribes → creates entry/task
- [ ] Text capture → registers → extracts → creates entry/task
- [ ] Offline capture → stored locally in `PAIOS_Captures/` → syncs when online
- [ ] Duplicate audio → detected by SHA256 on server (returns 200 with duplicate warning)
- [ ] Failed capture → retry works (status goes failed → pending → processing)
- [ ] Monthly archive created with metadata JSON
- [ ] Notifications appear for completed captures
- [ ] Server backup includes audio: `python -m app.cli backup --create`
- [ ] Device revocation works: `python -m app.cli devices --revoke <id>`

---

## Implementation Status Summary

| Feature | Status | Notes |
|---------|--------|-------|
| Capture registration (idempotent) | ✅ Implemented | `POST /register` |
| Voice audio upload | ✅ Implemented | `PUT /{uuid}/original` |
| Text capture processing | ✅ Implemented | In register call |
| SHA-256 deduplication | ✅ Implemented | Server-side |
| Transcription (Gemini) | ✅ Implemented | Via AIProvider |
| AI extraction → Entry/Task | ✅ Implemented | IntentRouter + confidence threshold |
| Telegram notification | ✅ Implemented | In `_notify` stage |
| Background worker | ✅ Implemented | `CaptureWorker` polls pending |
| Retry failed captures | ✅ Implemented | `POST /{uuid}/retry` |
| Pending count badge | ✅ Implemented | `GET /pending/count` |
| List captures with filters | ✅ Implemented | `GET /?status=...` |
| Device management (CLI) | ✅ Implemented | `python -m app.cli devices` |
| Device management (API) | ✅ Implemented | `POST/GET/DELETE /devices` (owner auth) |
| Full backup (DB + audio) | ✅ Implemented | `BackupService.create_full_backup()` |
| JSON export (user data) | ✅ Implemented | `BackupService.create_json_export()` |
| **Download original audio via API** | ❌ Not implemented | Use server backup or Mini App |
| **Multi-status filter in list** | ❌ Not implemented | Single status only — shortcut must paginate |
| **Client-side SHA-256** | ❌ Not in Shortcuts | Server handles it |
| **True background sync** | ❌ iOS limitation | Use automations + manual trigger |

---

## Required Backend Changes (If Any)

None — all documented API endpoints exist and work as specified. The shortcuts documentation has been corrected to match actual implementation.

If you need audio download endpoint, add to `app/api/captures.py`:
```python
@router.get("/{uuid}/original")
async def download_original(uuid: str, auth: Annotated[tuple[int, Device], Depends(verify_device_token)]):
    # Return FileResponse with capture.original_path
```

---

## Files Referenced

- `app/api/captures.py` — API endpoints
- `app/services/capture_processing.py` — Processing pipeline
- `app/services/backup.py` — Backup service
- `app/cli.py` — CLI commands
- `app/db/models.py` — Capture, Device, CaptureStatus, CaptureSource enums
- `app/workers/capture_worker.py` — Background worker