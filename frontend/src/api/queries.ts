import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './endpoints'
import { isAuthError } from './client'
import type { TaskTab, TodaySummaryOut } from './types'

export const queryKeys = {
  health: ['health'] as const,
  today: ['today', 'summary'] as const,
  screenTimeCombined: (date?: string) => ['screen-time', 'combined', date ?? 'today'] as const,
  tasks: (tab: TaskTab) => ['tasks', 'list', tab] as const,
  allTasks: ['tasks'] as const,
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

export function useTasksQuery(tab: TaskTab) {
  return useQuery({
    queryKey: queryKeys.tasks(tab),
    queryFn: ({ signal }) => api.listTasks(tab, signal),
    staleTime: 10_000,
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
      await queryClient.invalidateQueries({ queryKey: queryKeys.today })
    },
  })
}
