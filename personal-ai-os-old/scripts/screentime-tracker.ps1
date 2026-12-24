<#
.SYNOPSIS
    Легковесный трекер экранного времени для Personal AI OS.
    Считает время активного окна на ОСНОВНОМ мониторе (из двух) и отправляет на бэкенд.

.DESCRIPTION
    Каждые CheckIntervalSeconds проверяет активное окно. Если окно на основном мониторе —
    накапливает время по приложению. Каждые SendIntervalMinutes отправляет накопленное
    на бэкенд POST /api/screentime/ingest.

    Состояние хранится в JSON-файле (data/screentime/state.json), чтобы не терять
    накопленное при перезапуске скрипта.

    Требует Windows PowerShell 5.1+ или PowerShell 7+. Внешних модулей не требует.

.NOTES
    Запуск:  powershell -ExecutionPolicy Bypass -File .\scripts\screentime-tracker.ps1
    Токен:   задайте через переменную окружения SCREENTIME_INGEST_TOKEN
             или в файле config.json рядом со скриптом.
#>

[CmdletBinding()]
param(
    [string]$ConfigPath = "",
    [int]$CheckIntervalSeconds = 30,
    [int]$SendIntervalMinutes = 15,
    [switch]$Once
)

# ──────────────────────────────
# Конфигурация
# ──────────────────────────────

$scriptDir = Split-Path -Parent $PSCommandPath
if ([string]::IsNullOrWhiteSpace($ConfigPath)) {
    $ConfigPath = Join-Path $scriptDir "screentime-config.json"
}

$defaultConfig = @{
    BackendUrl        = "http://127.0.0.1:8000/api/screentime/ingest"
    IngestToken       = $env:SCREENTIME_INGEST_TOKEN
    CheckIntervalSeconds = $CheckIntervalSeconds
    SendIntervalMinutes  = $SendIntervalMinutes
    DataDir           = Join-Path (Split-Path -Parent $scriptDir) "data\screentime"
    StateFile         = "state.json"
    DefaultCategory   = "other"

    # app_name (ProcessName, регистронезависимо) → категория
    # Доступные категории: work, social, games, entertainment, reading, productivity, other
    Categories        = @{
        # Браузеры / работа
        "chrome"           = "work"
        "msedge"           = "work"
        "firefox"          = "work"
        "opera"            = "work"
        "brave"            = "work"
        # Соцсети и мессенджеры
        "discord"          = "social"
        "telegram"         = "social"
        "whatsapp"         = "social"
        "messenger"        = "social"
        "skype"            = "social"
        # Игры
        "steam"            = "games"
        "epicgameslauncher" = "games"
        "minecraft"        = "games"
        "riotclient"       = "games"
        "battle"           = "games"       # Battle.net
        "ea"               = "games"       # EA app
        # Развлечения
        "spotify"          = "entertainment"
        "vlc"              = "entertainment"
        "netflix"          = "entertainment"
        # Продуктивность / чтение
        "notion"           = "productivity"
        "obsidian"         = "productivity"
        "word"             = "work"
        "excel"            = "work"
        "powerpoint"       = "work"
        "outlook"          = "work"
        "code"             = "work"
        "devenv"           = "work"
        "pycharm"          = "work"
    }
}

# Загрузка конфига
$Config = $defaultConfig.Clone()
if (Test-Path $ConfigPath) {
    try {
        $fileConfig = Get-Content $ConfigPath -Raw | ConvertFrom-Json
        foreach ($prop in $fileConfig.PSObject.Properties) {
            $Config[$prop.Name] = $prop.Value
        }
        Write-Host "[screentime] Конфиг загружен из $ConfigPath"
    } catch {
        Write-Warning "[screentime] Не удалось прочитать конфиг. Используются значения по умолчанию."
    } finally {
    }
}

# Токен обязателен для отправки на бэкенд
if ([string]::IsNullOrWhiteSpace($Config.IngestToken)) {
    Write-Warning "[screentime] SCREENTIME_INGEST_TOKEN не задан! Отправка на бэкенд будет невозможна."
}

$DataDir = $Config.DataDir
$StateFilePath = Join-Path $DataDir $Config.StateFile

if (!(Test-Path $DataDir)) {
    New-Item -ItemType Directory -Path $DataDir -Force | Out-Null
}

# ──────────────────────────────
# Win32 API через C# (без внешних модулей)
# ──────────────────────────────

$Win32Source = @"
using System;
using System.Runtime.InteropServices;
using System.Diagnostics;

public class Win32 {
    [DllImport("user32.dll")]
    public static extern IntPtr GetForegroundWindow();

    [DllImport("user32.dll")]
    public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);

    [DllImport("user32.dll")]
    public static extern IntPtr MonitorFromWindow(IntPtr hwnd, uint dwFlags);

    [DllImport("user32.dll")]
    public static extern bool GetMonitorInfo(IntPtr hMonitor, ref MONITORINFO lpmi);

    [StructLayout(LayoutKind.Sequential)]
    public struct RECT {
        public int Left;
        public int Top;
        public int Right;
        public int Bottom;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct MONITORINFO {
        public uint cbSize;
        public RECT rcMonitor;
        public RECT rcWork;
        public uint dwFlags;
    }

    public const uint MONITORINFOF_PRIMARY = 0x00000001;
    public const uint MONITOR_DEFAULTTONULL = 0x00000000;

    /// <summary>
    /// Возвращает имя процесса активного окна (ProcessName без расширения) или null.
    /// </summary>
    public static string GetActiveProcessName() {
        IntPtr hwnd = GetForegroundWindow();
        if (hwnd == IntPtr.Zero) return null;
        uint pid = 0;
        GetWindowThreadProcessId(hwnd, out pid);
        if (pid == 0) return null;
        try {
            var p = Process.GetProcessById((int)pid);
            return p.ProcessName;
        } catch {
            return null;
        }
    }

    /// <summary>
    /// Возвращает true, если окно находится на основном (primary) мониторе.
    /// </summary>
    public static bool IsPrimaryMonitor(IntPtr hwnd) {
        if (hwnd == IntPtr.Zero) return false;
        IntPtr hMonitor = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONULL);
        if (hMonitor == IntPtr.Zero) return false;
        var info = new MONITORINFO();
        info.cbSize = (uint)Marshal.SizeOf(typeof(MONITORINFO));
        if (!GetMonitorInfo(hMonitor, ref info)) return false;
        return (info.dwFlags & MONITORINFOF_PRIMARY) != 0;
    }
}
"@

Add-Type -TypeDefinition $Win32Source -ErrorAction Stop

# ──────────────────────────────
# Вспомогательные функции
# ──────────────────────────────

function Get-Category {
    param([string]$AppName)
    if ([string]::IsNullOrWhiteSpace($AppName)) { return $Config.DefaultCategory }
    $lower = $AppName.ToLowerInvariant()
    foreach ($key in $Config.Categories.Keys) {
        if ($lower -like "*$key*") {
            return $Config.Categories[$key]
        }
    }
    return $Config.DefaultCategory
}

function Get-DisplayName {
    param([string]$AppName)
    # Читаемое имя для отображения — пока ProcessName, можно расширить через конфиг
    $map = @{
        "chrome" = "Google Chrome"
        "msedge" = "Microsoft Edge"
        "firefox" = "Firefox"
        "code" = "VS Code"
        "devenv" = "Visual Studio"
        "telegram" = "Telegram"
        "discord" = "Discord"
        "spotify" = "Spotify"
        "steam" = "Steam"
    }
    $lower = $AppName.ToLowerInvariant()
    if ($map.ContainsKey($lower)) { return $map[$lower] }
    return $AppName
}

function Load-State {
    if (!(Test-Path $StateFilePath)) {
        return @{
            version = 1
            lastApp = $null
            lastStart = $null
            accumulated = @{}
        }
    }
    try {
        $json = Get-Content $StateFilePath -Raw
        $state = $json | ConvertFrom-Json
        if (-not $state.PSObject.Properties.Name -contains "accumulated") {
            $state.accumulated = @{}
        }
        return $state
    } catch {
        Write-Warning "[screentime] Не удалось прочитать состояние: $($_.Exception.Message). Начинаем с чистого."
        return @{
            version = 1
            lastApp = $null
            lastStart = $null
            accumulated = @{}
        }
    }
}

function Save-State {
    param([hashtable]$State)
    $json = $State | ConvertTo-Json -Depth 10
    $json | Set-Content $StateFilePath -Encoding UTF8
}

# ──────────────────────────────
# Основная логика учёта
# ──────────────────────────────

function Add-Segment {
    param([hashtable]$State, [string]$AppName, [datetime]$StartTime, [datetime]$EndTime)
    if ([string]::IsNullOrWhiteSpace($AppName)) { return $State }
    if ($StartTime -ge $EndTime) { return $State }

    $seconds = [math]::Round(($EndTime - $StartTime).TotalSeconds)
    if ($seconds -le 0) { return $State }

    $dateKey = $StartTime.ToString("yyyy-MM-dd")
    if (-not $State.accumulated.Contains($dateKey)) {
        $State.accumulated[$dateKey] = @{}
    }
    if (-not $State.accumulated[$dateKey].Contains($AppName)) {
        $State.accumulated[$dateKey][$AppName] = @{
            app_name = (Get-DisplayName $AppName)
            category = (Get-Category $AppName)
            seconds = 0
        }
    }
    $State.accumulated[$dateKey][$AppName].seconds += [int]$seconds
    return $State
}

function Get-RecordsToSend {
    param([hashtable]$State)
    $records = @()
    foreach ($dateKey in $State.accumulated.Keys) {
        $dayEntries = $State.accumulated[$dateKey]
        foreach ($appName in $dayEntries.Keys) {
            $entry = $dayEntries[$appName]
            $record = @{
                device = "pc"
                app_name = $entry.app_name
                category = $entry.category
                duration_seconds = [int]$entry.seconds
                recorded_at = "${dateKey}T00:00:00Z"
            }
            $records += $record
        }
    }
    return $records
}

function Send-Records {
    param([hashtable]$State)
    if ([string]::IsNullOrWhiteSpace($Config.IngestToken)) {
        Write-Host "[screentime] Пропуск отправки: токен не задан."
        return $false
    }

    $records = Get-RecordsToSend -State $State
    if ($records.Count -eq 0) {
        Write-Host "[screentime] Нечего отправлять."
        return $true
    }

    # Формируем тело запроса (массив записей)
    $body = $records | ConvertTo-Json -Depth 5
    $headers = @{
        "Content-Type"       = "application/json"
        "X-Screentime-Token" = $Config.IngestToken
    }

    try {
        $response = Invoke-RestMethod -Uri $Config.BackendUrl -Method Post -Headers $headers -Body $body -TimeoutSec 20 -ContentType "application/json"
        Write-Host "[screentime] Отправлено записей: $($records.Count). Ответ: $($response | Out-String)"
        # Очищаем отправленное накопление (сохраняем lastApp/lastStart для продолжения)
        $State.accumulated = @{}
        Save-State -State $State
        return $true
    } catch {
        Write-Warning "[screentime] Ошибка отправки на бэкенд: $($_.Exception.Message)"
        return $false
    }
}

# ──────────────────────────────
# Главный цикл
# ──────────────────────────────

function Main {
    $State = Load-State
    $lastCheck = [datetime]::MinValue
    $nextSend = [datetime]::Now.AddMinutes($Config.SendIntervalMinutes)

    Write-Host "[screentime] Трекер запущен. Проверка каждые $($Config.CheckIntervalSeconds)с, отправка каждые $($Config.SendIntervalMinutes)м."
    Write-Host "[screentime] Сохранение состояния: $StateFilePath"

    try {
        while ($true) {
            $now = [datetime]::Now

            # 1. Проверяем активное окно
            $hwnd = [Win32]::GetForegroundWindow()
            $activeApp = [Win32]::GetActiveProcessName()
            # Проверяем основной монитор
            $onPrimary = $false
            try {
                $onPrimary = [Win32]::IsPrimaryMonitor($hwnd)
            } catch {
                $onPrimary = $false
            }

            if (-not [string]::IsNullOrWhiteSpace($activeApp) -and $onPrimary) {
                # Если приложение сменилось — закрываем предыдущий сегмент
                if ($State.lastApp -ne $activeApp) {
                    if ($State.lastStart -ne $null) {
                        $State = Add-Segment -State $State -AppName $State.lastApp -StartTime $State.lastStart -EndTime $now
                    }
                    $State.lastApp = $activeApp
                    $State.lastStart = $now
                    Save-State -State $State
                    Write-Host "[screentime] Активно: $activeApp (категория: $(Get-Category $activeApp))"
                }
            } else {
                # Окно не на основном мониторе или нет активного окна — закрываем сегмент
                if ($State.lastStart -ne $null) {
                    $State = Add-Segment -State $State -AppName $State.lastApp -StartTime $State.lastStart -EndTime $now
                    $State.lastApp = $null
                    $State.lastStart = $null
                    Save-State -State $State
                }
            }

            # 2. Отправка накопленного по расписанию
            if ($now -ge $nextSend) {
                Send-Records -State $State | Out-Null
                $nextSend = $now.AddMinutes($Config.SendIntervalMinutes)
            }

            if ($Once) { break }

            Start-Sleep -Seconds $Config.CheckIntervalSeconds
        }
    } catch {
        Write-Error "[screentime] Критическая ошибка: $($_.Exception.Message)"
    } finally {
        # При завершении — закрываем последний сегмент и сохраняем
        if ($State.lastStart -ne $null) {
            $State = Add-Segment -State $State -AppName $State.lastApp -StartTime $State.lastStart -EndTime ([datetime]::Now)
            $State.lastApp = $null
            $State.lastStart = $null
            Save-State -State $State
        }
        Write-Host "[screentime] Трекер остановлен. Состояние сохранено."
    }
}

Main
