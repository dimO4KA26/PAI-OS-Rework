import { apiClient } from './client'
import type {
  HabitCheckinOut,
  HealthResponse,
  ScreenTimeCombinedOut,
  TaskCreateInput,
  TaskOut,
  TaskRescheduleInput,
  TaskTab,
  TaskUpdateInput,
  TodaySummaryOut,
} from './types'

const HEALTH_ORIGIN = (() => {
  const raw = (import.meta.env.VITE_API_BASE_URL || '/api/v1').trim().replace(/\/+$/, '')
  if (raw.endsWith('/api/v1')) {
    return raw.slice(0, -'/api/v1'.length)
  }
  return ''
})()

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

  // POST /api/v1/habits/:habit_id/checkin
  toggleHabitCheckin(habitId: number, date?: string): Promise<HabitCheckinOut> {
    return apiClient.post<HabitCheckinOut>(
      `/habits/${habitId}/checkin`,
      date ? { date } : {},
    )
  },
}
