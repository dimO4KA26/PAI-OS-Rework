# iPhone Shortcut: Screen Time Upload Integration

This document describes the exact steps to add server upload functionality to your existing Screen Time collection Shortcut.

## Prerequisites

1. **Personal AI OS server** deployed and accessible via HTTPS
2. **Device registered** in Personal AI OS (see Device Registration below)
3. **iPhone with Shortcuts app** (iOS 15+)
4. **iCloud Drive enabled** (for Windows sync fallback)

---

## Device Registration

Before configuring the Shortcut, register your iPhone as a device in Personal AI OS:

### Via Telegram Bot
```
/device_add iPhone
```
The bot will return a **device token**. Save this securely - you'll need it for the Shortcut.

### Via API (if you have a device already)
```bash
curl -X POST https://your-server/api/v1/captures/devices \
  -H "Authorization: Bearer YOUR_OWNER_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"name": "iPhone"}'
```

---

## Shortcut Modification Steps

Open your existing Screen Time collection Shortcut and add the following actions **after** the JSON is created but **before** the Shortcut ends.

### 1. Save JSON Locally (Offline Queue)

**Action: Save File**
- **File**: `ScreenTime_<date>_<time>.json` (use "Ask Each Time" or generate from `collected_at`)
- **File Content**: `JSON` (the dictionary from your existing logic)
- **Location**: `iCloud Drive / Shortcuts / ScreenTime / pending /`
- **If File Exists**: `Replace` (or use unique timestamp in filename)

> **Why iCloud Drive?** This enables the Windows PC sync script to pick up files when iPhone is offline.

### 2. Upload to Server

**Action: Get Contents of URL**
- **URL**: `https://your-server/api/v1/screen-time/reports`
- **Method**: `POST`
- **Request Body**: `JSON` (same dictionary as saved above)
- **Headers**:
  - `Authorization`: `Bearer YOUR_DEVICE_TOKEN`
  - `Content-Type`: `application/json`
- **Show More**:
  - **Timeout**: `30` seconds
  - **Allow Untrusted Certificates**: `Off` (keep secure)

### 3. Handle Response

**Action: If** (check HTTP status)
- **Condition**: `Status Code` `is` `201` (Created)
  - **Then**: 
    - **Action: Delete File** (the pending file from step 1)
    - **Action: Show Notification** (optional) "✅ Screen Time synced"
- **Otherwise (Else)**:
  - **If**: `Status Code` `is` `409` (Conflict - duplicate)
    - **Then**: 
      - **Action: Delete File** (already on server)
      - **Action: Show Notification** "⚠️ Duplicate report"
  - **Otherwise**:
    - **Action: Show Notification** "❌ Sync failed, will retry"
    - **Keep the pending file** for retry

---

## Complete Action Sequence

Here's the exact sequence to add to your Shortcut:

```
1. [Your existing Screen Time collection logic]
   ↓
2. Get Dictionary Value "collected_at" from JSON → Variable: CollectedAt
3. Format Date CollectedAt → Custom Format: "yyyy-MM-dd_HH-mm-ss" → Variable: Timestamp
4. Save File
   - Name: "ScreenTime_" + Timestamp + ".json"
   - Content: [Your JSON dictionary]
   - Location: iCloud Drive / Shortcuts / ScreenTime / pending /
   - If File Exists: Replace
   ↓
5. Get Contents of URL
   - URL: https://your-server/api/v1/screen-time/reports
   - Method: POST
   - Request Body: JSON (your dictionary)
   - Headers:
     Authorization: Bearer YOUR_DEVICE_TOKEN
     Content-Type: application/json
   - Timeout: 30
   → Variable: UploadResponse
   ↓
6. If (UploadResponse:Status Code = 201)
   - Delete File (iCloud Drive / Shortcuts / ScreenTime / pending / ScreenTime_Timestamp.json)
   - Show Notification: "✅ Screen Time synced"
   Else
   - If (UploadResponse:Status Code = 409)
     - Delete File (iCloud Drive / Shortcuts / ScreenTime / pending / ScreenTime_Timestamp.json)
     - Show Notification: "⚠️ Already synced"
     Else
     - Show Notification: "❌ Sync failed (will retry)"
   End If
 End If
```

---

## Handling Offline/Failed Uploads

The **Windows PC sync script** (see `scripts/windows/screen_time_sync.py`) handles retries:

1. iPhone saves JSON to iCloud Drive `/pending/` folder
2. If upload fails, file stays in `/pending/`
3. Windows PC (when online) monitors `/pending/` and retries upload
4. On success: moves to `/processed/`
5. On permanent failure: moves to `/failed/`

### iPhone-Side Retry (Optional)

Add a **separate Shortcut** for manual retry:
- **Name**: "Screen Time - Retry Pending"
- **Action**: Get File `iCloud Drive / Shortcuts / ScreenTime / pending /`
- **Repeat with Each** file:
  - Get Contents of File → Get Dictionary from JSON
  - Upload to server (same as above)
  - On success: Delete file

Add to Home Screen for one-tap retry.

---

## iOS Automation Setup

### Daily Collection at 23:55

1. Open **Shortcuts** app → **Automation** tab
2. **Create Personal Automation**
3. **Time of Day** → `23:55` → `Daily`
4. **Next** → **Run Immediately** (disable "Ask Before Running")
5. **Add Action** → **Run Shortcut** → Select your Screen Time collection Shortcut
6. **Done**

### Manual Collection

Add the Shortcut to:
- **Home Screen** (tap to run)
- **Back Tap** (Settings → Accessibility → Touch → Back Tap → Double/Triple Tap)
- **Control Center** (Settings → Control Center → Add "Run Shortcut")
- **Siri** ("Hey Siri, run Screen Time collection")

### Retry on Network Change (Advanced)

1. **Create Personal Automation**
2. **Wi-Fi** → "When connecting to" → Your home Wi-Fi
3. **Run Shortcut** → "Screen Time - Retry Pending"

---

## Security Notes

- **Never share device token** in screenshots or logs
- **Use HTTPS only** - server enforces TLS
- **Token is sent in Authorization header** - not in URL or body
- **Shortcuts don't log headers** by default
- **Delete pending files after successful upload** - no local data retention needed

---

## Troubleshooting

| Issue | Solution |
|-------|----------|
| 401 Unauthorized | Check DEVICE_TOKEN matches registered device |
| 409 Conflict | Duplicate - file already uploaded, safe to delete |
| Timeout | Check network, increase timeout to 60s |
| File not in iCloud | Ensure iCloud Drive enabled for Shortcuts |
| Windows not syncing | Check Task Scheduler, run script manually first |

---

## Testing Checklist

- [ ] Device registered and token saved
- [ ] Shortcut saves JSON to iCloud Drive `/pending/`
- [ ] Shortcut uploads to server (201 Created)
- [ ] Duplicate upload returns 409 (idempotent)
- [ ] Failed upload leaves file in `/pending/`
- [ ] Windows script picks up pending file
- [ ] Windows script moves to `/processed/` on success
- [ ] Daily automation runs at 23:55
- [ ] Manual run works from Home Screen