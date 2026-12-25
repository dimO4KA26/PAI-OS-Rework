import { useCallback, useState } from 'react'
import { api } from '../api/endpoints'
import { getReadableErrorMessage } from '../api/client'
import { triggerHaptic } from '../api/telegram'
import { useInvalidateTaskQueries } from '../api/queries'
import type { DueSource, TaskCreateInput, TaskOut } from '../api/types'
import { useToast } from '../context/useToast'

export function useTaskActions() {
  const invalidateTaskQueries = useInvalidateTaskQueries()
  const { showToast } = useToast()
  const [pendingTaskId, setPendingTaskId] = useState<number | null>(null)

  const handleToggleComplete = useCallback(
    async (task: TaskOut) => {
      setPendingTaskId(task.id)
      const wasDone = task.status === 'done'
      try {
        if (wasDone) {
          await api.reopenTask(task.id)
          await invalidateTaskQueries()
          showToast({
            message: 'Задача возвращена в работу',
            actionLabel: 'Отменить',
            onAction: async () => {
              await api.completeTask(task.id)
              await invalidateTaskQueries()
            },
          })
        } else {
          await api.completeTask(task.id)
          await invalidateTaskQueries()
          showToast({
            message: 'Задача выполнена',
            variant: 'success',
            actionLabel: 'Отменить',
            onAction: async () => {
              await api.reopenTask(task.id)
              await invalidateTaskQueries()
            },
          })
        }
      } catch (err) {
        triggerHaptic('error')
        showToast({
          message: getReadableErrorMessage(err),
          variant: 'error',
        })
      } finally {
        setPendingTaskId(null)
      }
    },
    [invalidateTaskQueries, showToast],
  )

  const handleReschedule = useCallback(
    async (task: TaskOut, newDueAtIso: string | null, label: string) => {
      setPendingTaskId(task.id)
      const prevDueAt = task.due_at
      const prevDueSource: DueSource =
        task.due_source === 'explicit' || task.due_source === 'ai' || task.due_source === 'manual'
          ? task.due_source
          : 'manual'

      try {
        await api.rescheduleTask(task.id, {
          due_at: newDueAtIso,
          due_source: 'manual',
        })
        await invalidateTaskQueries()
        showToast({
          message: `Перенесено ${label}`,
          variant: 'success',
          actionLabel: 'Отменить',
          onAction: async () => {
            await api.rescheduleTask(task.id, {
              due_at: prevDueAt,
              due_source: prevDueSource,
            })
            await invalidateTaskQueries()
          },
        })
      } catch (err) {
        triggerHaptic('error')
        showToast({
          message: getReadableErrorMessage(err),
          variant: 'error',
        })
      } finally {
        setPendingTaskId(null)
      }
    },
    [invalidateTaskQueries, showToast],
  )

  const handleRename = useCallback(
    async (task: TaskOut, nextTitle: string) => {
      setPendingTaskId(task.id)
      try {
        await api.updateTask(task.id, { title: nextTitle })
        await invalidateTaskQueries()
        showToast({
          message: 'Название обновлено',
          variant: 'success',
        })
      } catch (err) {
        triggerHaptic('error')
        showToast({
          message: getReadableErrorMessage(err),
          variant: 'error',
        })
        throw err
      } finally {
        setPendingTaskId(null)
      }
    },
    [invalidateTaskQueries, showToast],
  )

  const handleDelete = useCallback(
    async (task: TaskOut) => {
      setPendingTaskId(task.id)
      const snapshot = {
        title: task.title,
        description: task.description,
        due_at: task.due_at,
        due_source: (task.due_source as DueSource) || 'manual',
        wasDone: task.status === 'done',
      }

      try {
        await api.deleteTask(task.id)
        await invalidateTaskQueries()
        showToast({
          message: 'Задача удалена',
          actionLabel: 'Отменить',
          onAction: async () => {
            const restored = await api.createTask({
              title: snapshot.title,
              description: snapshot.description,
              due_at: snapshot.due_at,
              due_source: snapshot.due_source,
            })
            if (snapshot.wasDone) {
              await api.completeTask(restored.id)
            }
            await invalidateTaskQueries()
          },
        })
      } catch (err) {
        triggerHaptic('error')
        showToast({
          message: getReadableErrorMessage(err),
          variant: 'error',
        })
      } finally {
        setPendingTaskId(null)
      }
    },
    [invalidateTaskQueries, showToast],
  )

  const handleCreateTask = useCallback(
    async (input: TaskCreateInput) => {
      const created = await api.createTask(input)
      await invalidateTaskQueries()
      triggerHaptic('success')
      showToast({
        message: created.due_at ? 'Задача добавлена со сроком' : 'Задача добавлена',
        variant: 'success',
      })
      return created
    },
    [invalidateTaskQueries, showToast],
  )

  return {
    pendingTaskId,
    handleToggleComplete,
    handleReschedule,
    handleRename,
    handleDelete,
    handleCreateTask,
  }
}
