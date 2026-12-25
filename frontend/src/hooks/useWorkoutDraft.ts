import { useSyncExternalStore } from 'react'
import type { WorkoutDraft } from '../lib/progressForms'

/**
 * The unsaved workout lives outside React so that closing the sheet or
 * switching tabs never throws away the sets the owner already typed.
 * It is kept in memory only and is cleared after a successful save.
 */
let storedDraft: WorkoutDraft | null = null
const listeners = new Set<() => void>()

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export function getStoredWorkoutDraft(): WorkoutDraft | null {
  return storedDraft
}

export function setStoredWorkoutDraft(next: WorkoutDraft | null): void {
  storedDraft = next
  listeners.forEach((listener) => listener())
}

export function useStoredWorkoutDraft(): WorkoutDraft | null {
  return useSyncExternalStore(subscribe, getStoredWorkoutDraft)
}
