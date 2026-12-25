import { apiClient } from './client'
import type {
  BaseCategory,
  CaptureCreateInput,
  CaptureOut,
  EntryOut,
  ExerciseCreateInput,
  ExerciseOut,
  HabitCalendarOut,
  HabitCheckinOut,
  HabitCreateInput,
  HabitNoteOut,
  HabitOut,
  HealthResponse,
  ScreenTimeCombinedOut,
  ScreenTimeDailyOut,
  TaskCreateInput,
  TaskOut,
  TaskRescheduleInput,
  TaskTab,
  TaskUpdateInput,
  TodaySummaryOut,
  WorkoutSessionCreateInput,
  WorkoutSessionOut,
} from './types'

const HEALTH_ORIGIN = (() => {
  const raw = (import.meta.env.VITE_API_BASE_URL || '/api/v1').trim().replace(/\/+$/, '')
  if (raw.endsWith('/api/v1')) {
    return raw.slice(0, -'/api/v1'.length)
  }
  return ''
})()

function queryString(values: Record<string, string | number | null | undefined>): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(values)) {
    if (value !== null && value !== undefined && value !== '') {
      params.set(key, String(value))
    }
  }
  const result = params.toString()
  return result ? `?${result}` : ''
}

/**
 * Calls ONLY real backend endpoints defined in backend/app/api/.
 */
export const api = {
  // GET /api/health (public, no auth required)
  getHealth(signal?: AbortSignal): Promise<HealthResponse> {
    return apiClient.get<HealthResponse>('/api/health', { requiresAuth: false, signal }, HEALTH_ORIGIN)
  },

  // GET /api/v1/today/summary
  getTodaySummary(signal?: AbortSignal): Promise<TodaySummaryOut> {
    return apiClient.get<TodaySummaryOut>('/today/summary', { signal })
  },

  // POST /api/v1/today/summary/refresh
  refreshTodaySummary(): Promise<TodaySummaryOut> {
    return apiClient.post<TodaySummaryOut>('/today/summary/refresh')
  },

  // GET /api/v1/screen-time/reports/combined?date=YYYY-MM-DD
  getScreenTimeCombined(date?: string, signal?: AbortSignal): Promise<ScreenTimeCombinedOut> {
    const query = date ? `?date=${encodeURIComponent(date)}` : ''
    return apiClient.get<ScreenTimeCombinedOut>(`/screen-time/reports/combined${query}`, { signal })
  },

  // GET /api/v1/screen-time/reports/daily?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD
  getScreenTimeDaily(
    startDate: string,
    endDate: string,
    signal?: AbortSignal,
  ): Promise<ScreenTimeDailyOut> {
    const query = queryString({ start_date: startDate, end_date: endDate })
    return apiClient.get<ScreenTimeDailyOut>(`/screen-time/reports/daily${query}`, { signal })
  },

  // GET /api/v1/tasks?tab=active|someday|done|overdue
  listTasks(tab: TaskTab, signal?: AbortSignal): Promise<TaskOut[]> {
    return apiClient.get<TaskOut[]>(`/tasks?tab=${encodeURIComponent(tab)}`, { signal })
  },

  // POST /api/v1/tasks
  createTask(payload: TaskCreateInput): Promise<TaskOut> {
    return apiClient.post<TaskOut>('/tasks', payload)
  },

  // PATCH /api/v1/tasks/:task_id
  updateTask(taskId: number, payload: TaskUpdateInput): Promise<TaskOut> {
    return apiClient.patch<TaskOut>(`/tasks/${taskId}`, payload)
  },

  // POST /api/v1/tasks/:task_id/complete
  completeTask(taskId: number): Promise<TaskOut> {
    return apiClient.post<TaskOut>(`/tasks/${taskId}/complete`)
  },

  // POST /api/v1/tasks/:task_id/reopen
  reopenTask(taskId: number): Promise<TaskOut> {
    return apiClient.post<TaskOut>(`/tasks/${taskId}/reopen`)
  },

  // POST /api/v1/tasks/:task_id/reschedule
  rescheduleTask(taskId: number, payload: TaskRescheduleInput): Promise<TaskOut> {
    return apiClient.post<TaskOut>(`/tasks/${taskId}/reschedule`, payload)
  },

  // DELETE /api/v1/tasks/:task_id
  deleteTask(taskId: number): Promise<void> {
    return apiClient.delete<void>(`/tasks/${taskId}`)
  },

  // GET /api/v1/entries?category=recent|video|movie|product&q=...
  listEntries(
    category: BaseCategory = 'recent',
    q = '',
    signal?: AbortSignal,
  ): Promise<EntryOut[]> {
    const query = queryString({ category, q: q.trim(), limit: 100 })
    return apiClient.get<EntryOut[]>(`/entries${query}`, { signal })
  },

  // POST /api/v1/captures
  createCapture(payload: CaptureCreateInput): Promise<CaptureOut> {
    return apiClient.post<CaptureOut>('/captures', payload)
  },

  // POST /api/v1/captures/upload (multipart/form-data)
  uploadCapture(
    kind: 'photo' | 'voice',
    file: File,
    caption = '',
  ): Promise<CaptureOut> {
    const form = new FormData()
    form.append('kind', kind)
    form.append('file', file)
    if (caption.trim()) form.append('caption', caption.trim())
    return apiClient.post<CaptureOut>('/captures/upload', form)
  },

  // GET /api/v1/workouts/sessions
  listWorkoutSessions(signal?: AbortSignal): Promise<WorkoutSessionOut[]> {
    return apiClient.get<WorkoutSessionOut[]>('/workouts/sessions', { signal })
  },

  // POST /api/v1/workouts/sessions
  createWorkoutSession(payload: WorkoutSessionCreateInput): Promise<WorkoutSessionOut> {
    return apiClient.post<WorkoutSessionOut>('/workouts/sessions', payload)
  },

  // GET /api/v1/workouts/exercises
  listExercises(signal?: AbortSignal): Promise<ExerciseOut[]> {
    return apiClient.get<ExerciseOut[]>('/workouts/exercises', { signal })
  },

  // POST /api/v1/workouts/exercises
  createExercise(payload: ExerciseCreateInput): Promise<ExerciseOut> {
    return apiClient.post<ExerciseOut>('/workouts/exercises', payload)
  },

  // GET /api/v1/habits
  listHabits(signal?: AbortSignal): Promise<HabitOut[]> {
    return apiClient.get<HabitOut[]>('/habits', { signal })
  },

  // POST /api/v1/habits
  createHabit(payload: HabitCreateInput): Promise<HabitOut> {
    return apiClient.post<HabitOut>('/habits', payload)
  },

  // GET /api/v1/habits/calendar?month=YYYY-MM
  getHabitCalendar(month?: string, signal?: AbortSignal): Promise<HabitCalendarOut> {
    const query = queryString({ month })
    return apiClient.get<HabitCalendarOut>(`/habits/calendar${query}`, { signal })
  },

  // GET /api/v1/habits/:habit_id/notes
  listHabitNotes(habitId: number, signal?: AbortSignal): Promise<HabitNoteOut[]> {
    return apiClient.get<HabitNoteOut[]>(`/habits/${habitId}/notes`, { signal })
  },

  // POST /api/v1/habits/:habit_id/checkin
  toggleHabitCheckin(habitId: number, date?: string): Promise<HabitCheckinOut> {
    return apiClient.post<HabitCheckinOut>(
      `/habits/${habitId}/checkin`,
      date ? { date } : {},
    )
  },
}
