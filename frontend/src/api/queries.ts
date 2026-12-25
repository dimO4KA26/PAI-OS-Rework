import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './endpoints'
import { isAuthError } from './client'
import type {
  BaseCategory,
  ExerciseCreateInput,
  ExerciseOut,
  HabitCreateInput,
  TaskTab,
  TodaySummaryOut,
  WorkoutSessionCreateInput,
  WorkoutSessionOut,
} from './types'

export const queryKeys = {
  health: ['health'] as const,
  today: ['today', 'summary'] as const,
  screenTimeCombined: (date?: string) => ['screen-time', 'combined', date ?? 'today'] as const,
  screenTimeDaily: (startDate: string, endDate: string) =>
    ['screen-time', 'daily', startDate, endDate] as const,
  tasks: (tab: TaskTab) => ['tasks', 'list', tab] as const,
  allTasks: ['tasks'] as const,
  entries: (category: BaseCategory, query: string) =>
    ['entries', 'list', category, query.trim()] as const,
  allEntries: ['entries'] as const,
  captures: ['captures'] as const,
  workouts: ['workouts', 'sessions'] as const,
  exercises: ['workouts', 'exercises'] as const,
  habits: ['habits'] as const,
  habitList: ['habits', 'list'] as const,
  habitCalendar: (month: string) => ['habits', 'calendar', month] as const,
  habitNotes: (habitId: number) => ['habits', 'notes', habitId] as const,
}

function defaultRetry(failureCount: number, error: unknown): boolean {
  if (isAuthError(error)) return false
  return failureCount < 1
}

export function useHealthQuery() {
  return useQuery({
    queryKey: queryKeys.health,
    queryFn: ({ signal }) => api.getHealth(signal),
    staleTime: 60_000,
    retry: 1,
  })
}

export function useTodayQuery() {
  return useQuery({
    queryKey: queryKeys.today,
    queryFn: ({ signal }) => api.getTodaySummary(signal),
    staleTime: 15_000,
    retry: defaultRetry,
  })
}

export function useScreenTimeCombinedQuery(date?: string, enabled = true) {
  return useQuery({
    queryKey: queryKeys.screenTimeCombined(date),
    queryFn: ({ signal }) => api.getScreenTimeCombined(date, signal),
    staleTime: 15_000,
    enabled,
    retry: defaultRetry,
  })
}

export function useScreenTimeDailyQuery(startDate: string, endDate: string, enabled = true) {
  return useQuery({
    queryKey: queryKeys.screenTimeDaily(startDate, endDate),
    queryFn: ({ signal }) => api.getScreenTimeDaily(startDate, endDate, signal),
    staleTime: 15_000,
    enabled,
    retry: defaultRetry,
  })
}

export function useTasksQuery(tab: TaskTab) {
  return useQuery({
    queryKey: queryKeys.tasks(tab),
    queryFn: ({ signal }) => api.listTasks(tab, signal),
    staleTime: 10_000,
    retry: defaultRetry,
  })
}

export function useEntriesQuery(category: BaseCategory, query = '') {
  const normalizedQuery = query.trim()
  return useQuery({
    queryKey: queryKeys.entries(category, normalizedQuery),
    queryFn: ({ signal }) => api.listEntries(category, normalizedQuery, signal),
    staleTime: 10_000,
    retry: defaultRetry,
  })
}

export function useWorkoutSessionsQuery() {
  return useQuery({
    queryKey: queryKeys.workouts,
    queryFn: ({ signal }) => api.listWorkoutSessions(signal),
    staleTime: 15_000,
    retry: defaultRetry,
  })
}

export function useExercisesQuery(enabled = true) {
  return useQuery({
    queryKey: queryKeys.exercises,
    queryFn: ({ signal }) => api.listExercises(signal),
    staleTime: 60_000,
    enabled,
    retry: defaultRetry,
  })
}

export function useHabitsQuery() {
  return useQuery({
    queryKey: queryKeys.habitList,
    queryFn: ({ signal }) => api.listHabits(signal),
    staleTime: 15_000,
    retry: defaultRetry,
  })
}

export function useHabitCalendarQuery(month: string, enabled = true) {
  return useQuery({
    queryKey: queryKeys.habitCalendar(month),
    queryFn: ({ signal }) => api.getHabitCalendar(month, signal),
    staleTime: 30_000,
    enabled,
    retry: defaultRetry,
  })
}

export function useHabitNotesQuery(habitId: number | null, enabled = true) {
  return useQuery({
    queryKey: queryKeys.habitNotes(habitId ?? 0),
    queryFn: ({ signal }) => api.listHabitNotes(habitId as number, signal),
    staleTime: 15_000,
    enabled: enabled && habitId !== null,
    retry: defaultRetry,
  })
}

export function useInvalidateTaskQueries() {
  const queryClient = useQueryClient()
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: queryKeys.today }),
      queryClient.invalidateQueries({ queryKey: queryKeys.allTasks }),
    ])
}

export function useInvalidateCaptureQueries() {
  const queryClient = useQueryClient()
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: queryKeys.today }),
      queryClient.invalidateQueries({ queryKey: queryKeys.allTasks }),
      queryClient.invalidateQueries({ queryKey: queryKeys.allEntries }),
      queryClient.invalidateQueries({ queryKey: queryKeys.captures }),
    ])
}

export function useRefreshTodaySummaryMutation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => api.refreshTodaySummary(),
    onSuccess: (data: TodaySummaryOut) => {
      queryClient.setQueryData(queryKeys.today, data)
    },
  })
}

export function useToggleHabitMutation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ habitId, date }: { habitId: number; date?: string }) =>
      api.toggleHabitCheckin(habitId, date),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.today }),
        queryClient.invalidateQueries({ queryKey: queryKeys.habits }),
      ])
    },
  })
}

/** POST /habits, then refresh the habit list, the calendar heatmap and «Сегодня». */
export function useCreateHabitMutation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: HabitCreateInput) => api.createHabit(payload),
    onSuccess: async () => {
      await Promise.all([
        // ['habits'] is the prefix of the list, calendar and notes keys.
        queryClient.invalidateQueries({ queryKey: queryKeys.habits }),
        queryClient.invalidateQueries({ queryKey: queryKeys.today }),
      ])
    },
  })
}

/** POST /workouts/exercises; the new exercise is usable in the form right away. */
export function useCreateExerciseMutation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: ExerciseCreateInput) => api.createExercise(payload),
    onSuccess: async (created: ExerciseOut) => {
      queryClient.setQueryData<ExerciseOut[]>(queryKeys.exercises, (current) =>
        current && !current.some((item) => item.id === created.id) ? [...current, created] : current,
      )
      await queryClient.invalidateQueries({ queryKey: queryKeys.exercises })
    },
  })
}

/** POST /workouts/sessions, then reload the real session list. */
export function useCreateWorkoutSessionMutation() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: WorkoutSessionCreateInput) => api.createWorkoutSession(payload),
    onSuccess: async (created: WorkoutSessionOut) => {
      // Show the saved session at once, then confirm it with a real refetch.
      queryClient.setQueryData<WorkoutSessionOut[]>(queryKeys.workouts, (current) =>
        current ? [created, ...current.filter((item) => item.id !== created.id)] : current,
      )
      await queryClient.invalidateQueries({ queryKey: queryKeys.workouts })
    },
  })
}
