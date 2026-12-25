import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import { authApi } from '@/api';
import { useAIChatSheetStore } from '@/pages/AIChat/aiChatSheetStore';
import { usePoolStore } from './pool';

interface User {
  id: number;
  nickname?: string | null;
  username: string;
  role: 'admin' | 'user';
  /** True ⇒ RequireAuth forces a redirect to /change-password */
  must_change_password?: boolean;
}

interface AuthState {
  token: string | null;
  refreshToken: string | null;
  user: User | null;
  isAuthenticated: boolean;
  login: (username: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  clearSession: () => void;
  session: number;
  setTokens: (access: string, refresh: string) => Promise<void>;
  setUser: (user: User | null) => void;
}

export const useAuthStore = create<AuthState>()(
  persist(
    (set, get) => ({
      session: 0,
      token: null,
      refreshToken: null,
      user: null,
      isAuthenticated: false,

      login: async (username, password) => {
        // Let axios errors propagate so the caller (Login page) can
        // distinguish 401 (bad credentials) from 5xx (server fault)
        // instead of collapsing them into one generic message.
        const { data } = await authApi.login({ username, password });
        localStorage.setItem('token', data.access_token);
        localStorage.setItem('refresh_token', data.refresh_token);
        set({
          session: get().session + 1,
          token: data.access_token,
          refreshToken: data.refresh_token,
          user: data.user,
          isAuthenticated: true,
        });
      },

      logout: async () => {
        const pending = authApi.logout();
        get().clearSession();
        await pending.catch(() => undefined);
      },

      clearSession: () => {
        useAIChatSheetStore.setState(useAIChatSheetStore.getInitialState());
        usePoolStore.setState(usePoolStore.getInitialState());
        localStorage.removeItem('ad-research:command-palette:recent');
        localStorage.removeItem('token');
        localStorage.removeItem('refresh_token');
        set({ session: get().session + 1, token: null, refreshToken: null, user: null, isAuthenticated: false });
      },

      setTokens: async (access, refresh) => {
        localStorage.setItem('token', access);
        if (refresh) localStorage.setItem('refresh_token', refresh);
        else localStorage.removeItem('refresh_token');
        set({ token: access, refreshToken: refresh || null, isAuthenticated: true, user: null, session: get().session + 1 });
        try {
          const { data: user } = await authApi.me();
          if (get().token === access) set({ user });
        } catch {
          // RequireAuth retries identity verification before showing private views.
        }
      },

      setUser: (user) => set({ user }),
    }),
    {
      name: 'auth-storage',
      partialize: (state) => ({
        token: state.token,
        refreshToken: state.refreshToken,
        user: state.user,
        isAuthenticated: state.isAuthenticated,
      }),
    }
  )
);
