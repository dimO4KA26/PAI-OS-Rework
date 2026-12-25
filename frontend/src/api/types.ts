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
  /** Let the backend detect a deadline from the title and use it (source "ai"). */
  auto_parse_due?: boolean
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

export interface ScreenTimeDailyDay {
  date: string
  total_seconds: number
  reports_count: number
  devices: ScreenTimeDeviceBreakdown[]
}

export interface ScreenTimeDailyOut {
  timezone: string
  start_date: string | null
  end_date: string | null
  days: ScreenTimeDailyDay[]
}

export type BaseCategory = 'recent' | 'video' | 'movie' | 'product'

export interface EntryOut {
  id: number
  kind: 'note' | 'entry' | 'video' | 'movie' | 'product' | string | null
  source: string | null
  title: string
  content: string
  summary: string
  url: string | null
  status: string | null
  rating: number | null
  note: string | null
  poster_url: string | null
  year: number | null
  genres: string[]
  overview: string | null
  vote_average: number | null
  price: number | null
  currency: string | null
  image_url: string | null
  description: string | null
  tags: string[]
  tmdb_status: string | null
  offers_checked_at: string | null
  metadata: Record<string, unknown>
  created_at: string
  updated_at: string
}

export interface CaptureOut {
  id: number
  source: 'text' | 'link' | 'video' | 'photo' | 'voice' | string
  status: string
  error: string | null
  result: Record<string, unknown> | null
  created_at: string
  updated_at: string
}

export interface CaptureCreateInput {
  /** "auto" lets the backend detect video / link / text from the payload. */
  source: 'auto' | 'text' | 'link' | 'video'
  text?: string | null
  url?: string | null
  title?: string | null
}

export type WeightMode = 'bodyweight' | 'weighted' | 'assisted' | 'external'
export type MuscleGroup = 'chest' | 'back' | 'shoulders' | 'arms' | 'legs' | 'core'
export type MovementPattern = 'push' | 'pull' | 'legs' | 'core'

/** Row of GET /api/v1/workouts/exercises (ExerciseOut). */
export interface ExerciseOut {
  id: number
  name: string
  weight_mode: WeightMode | string
  muscle_group: MuscleGroup | string
  movement_pattern: MovementPattern | string
  created_at: string
  updated_at: string
}

/** Body of POST /api/v1/workouts/exercises (ExerciseCreate). */
export interface ExerciseCreateInput {
  name: string
  weight_mode: WeightMode
  muscle_group: MuscleGroup
  movement_pattern: MovementPattern
}

/** One set inside POST /api/v1/workouts/sessions (SetIn). */
export interface WorkoutSetInput {
  exercise_id: number
  reps: number
  added_weight_kg: number
  rir: number | null
}

/** Body of POST /api/v1/workouts/sessions (SessionCreate). */
export interface WorkoutSessionCreateInput {
  date: string
  duration_seconds: number | null
  body_weight_kg: number | null
  sleep_hours: number | null
  sleep_quality: number | null
  notes: string | null
  sets: WorkoutSetInput[]
}

export interface WorkoutSetOut {
  exercise_id: number
  reps: number
  added_weight_kg: number
  rir: number | null
}

export interface WorkoutSetSummaryOut extends WorkoutSetOut {
  effective_weight_kg: number | null
}

export interface WorkoutExerciseSummaryOut {
  exercise_id: number
  name: string
  weight_mode: string | null
  muscle_group: string | null
  movement_pattern: string | null
  sets_count: number
  total_reps: number
  best_reps: number
  tonnage_kg: number | null
  max_effective_weight_kg: number | null
  max_added_weight_kg: number
  added_tonnage_kg: number
  avg_rir: number | null
  sets: WorkoutSetSummaryOut[]
}

export interface WorkoutSessionSummaryOut {
  session_id: number | null
  date: string | null
  total_sets: number
  total_reps: number
  tonnage_kg: number | null
  tonnage_complete: boolean
  sets_by_muscle_group: Record<string, number>
  sets_by_movement_pattern: Record<string, number>
  pull_push: {
    push_sets: number
    pull_sets: number
    legs_sets: number
    core_sets: number
    ratio: number | null
    imbalance: boolean
    imbalance_reason: string | null
  }
  avg_rir: number | null
  rir_sets_count: number
  recovery: {
    sleep_hours: number | null
    sleep_quality: number | null
    notes: string | null
    body_weight_kg: number | null
    duration_seconds: number | null
  }
  exercises: WorkoutExerciseSummaryOut[]
}

export interface WorkoutSessionOut {
  id: number
  date: string
  started_at: string | null
  ended_at: string | null
  duration_seconds: number | null
  body_weight_kg: number | null
  sleep_hours: number | null
  sleep_quality: number | null
  notes: string | null
  sets: WorkoutSetOut[]
  summary: WorkoutSessionSummaryOut
  comparison: unknown | null
  ai_review: string | null
  ai_model: string | null
  ai_reviewed_at: string | null
  created_at: string
  updated_at: string
}

export interface HabitOut {
  id: number
  name: string
  description: string | null
  is_active: boolean
  schedule_json: Record<string, unknown>
  done_today: boolean
  created_at: string
  updated_at: string
}

/** Body of POST /api/v1/habits (HabitCreate). */
export interface HabitCreateInput {
  name: string
  description?: string | null
}

export interface HabitNoteOut {
  id: number
  habit_id: number
  date: string | null
  note: string
  created_at: string
  updated_at: string
}

export interface HabitCalendarDay {
  date: string
  completed: number
  total: number
  percent: number
}

export interface HabitCalendarOut {
  month: string
  total_active: number
  days: HabitCalendarDay[]
}
