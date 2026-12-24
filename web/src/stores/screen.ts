import { useMemo } from 'react';
import { createStore, useStore } from 'zustand';
import { persist } from 'zustand/middleware';
import { useAuthStore } from '@/stores/auth';
import type { ScreenFilters } from '@/types/screen';

interface ScreenState {
  saved?: ScreenFilters;
  save: (filters: ScreenFilters) => void;
}

// The legacy unscoped key has no owner. Never import another user's last filters.
export function useScreenStore() {
  const userId = useAuthStore(s => s.user?.id);
  const session = useAuthStore(s => s.session);
  const store = useMemo(() => {
    const createState = (set: (update: Partial<ScreenState>) => void): ScreenState => ({
      save: saved => {
        if (session === useAuthStore.getState().session) set({ saved });
      },
    });
    return userId == null
      ? createStore<ScreenState>()(createState)
      : createStore<ScreenState>()(persist(createState, { name: `screen-storage:${userId}` }));
  }, [userId, session]);
  return useStore(store);
}
