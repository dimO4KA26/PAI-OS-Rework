export type TaskTab = 'active' | 'someday' | 'done' | 'overdue'

export type DueSource = 'explicit' | 'ai' | 'manual'

export interface HealthResponse {
  status: string
  version: string
  app_version: string
  APP_VERSION: string
  sha: string
  SHA: string
  date: string | null
  build_date: string | null
}

export interface TaskOut {
  id: number
  title: string
  description: string | null
  status: string
  due_at: string | null
  due_source: DueSource | string
  completed_at: string | null
  entry_id: number | null
  created_at: string
  updated_at: string
}

export interface TaskCreateInput {
  title: string
  description?: string | null
  due_at?: string | null
  due_source?: DueSource | null
}

export interface TaskUpdateInput {
  title?: string | null
  description?: string | null
  due_at?: string | null
  due_source?: DueSource | null
}

export interface TaskRescheduleInput {
  due_at: string | null
  due_source?: DueSource | null
}

export interface ScreenTimeTodaySummary {
  total_seconds: number
  reports_count: number
  has_data: boolean
}

export interface HabitTodayOut {
  id: number
  name: string
  description: string | null
  is_active: boolean
  done_today: boolean
}

export interface TodaySummaryOut {
  date: string
  timezone: string
  tasks: TaskOut[]
  tasks_total: number
  total_today: number
  tasks_done: number
  done_today: number
  percent_done: number
  screen_time: ScreenTimeTodaySummary
  habits: HabitTodayOut[]
  habits_total: number
  habits_done: number
  data_version: string | null
  ai_summary: string | null
  ai_generated_at: string | null
  ai_data_version: string | null
  ai_cached: boolean
  ai_stale: boolean
  ai_available: boolean | null
  ai_error: string | null
}

export interface HabitCheckinOut {
  habit_id: number
  date: string
  completed: boolean
}

export interface ScreenTimeAppItem {
  name: string
  duration_seconds: number
  category: string
}

export interface ScreenTimeDeviceBreakdown {
  device_id: number | null
  device_name: string | null
  platform: string | null
  collected_at: string
  reported_total_seconds: number
  computed_apps_total_seconds: number
  discrepancy_seconds: number
  apps: ScreenTimeAppItem[]
}

export interface ScreenTimeCombinedOut {
  date: string
  timezone: string
  total_seconds: number
  reports_count: number
  devices: ScreenTimeDeviceBreakdown[]
  top_apps: ScreenTimeAppItem[]
}
