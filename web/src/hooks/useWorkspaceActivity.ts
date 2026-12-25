import { useEffect, useRef } from 'react';
import client from '@/api/client';
import { taskFor } from '@/navigation';
import { useAuthStore } from '@/stores/auth';

export function useWorkspaceActivity(pathname: string) {
  const uid = useAuthStore(s => s.user?.id);
  const session = useAuthStore(s => s.session);
  const area = taskFor(pathname)?.group.label;
  const tracked = !!area;
  const last = useRef(0);
  useEffect(() => {
    if (!uid || !area) return;
    let seen = false;
    let timer: number;
    const visible = () => {
      window.clearTimeout(timer);
      if (seen || document.hidden) return;
      timer = window.setTimeout(() => {
        if (document.hidden) return;
        seen = true;
        void client.post('/activity', {event:'view', area}).catch(() => {});
      }, 1200);
    };
    visible();
    document.addEventListener('visibilitychange', visible);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener('visibilitychange', visible);
    };
  }, [area, pathname, session, uid]);

  useEffect(() => { last.current = 0; }, [session, uid]);

  useEffect(() => {
    if (!area || !uid) return;
    const interact = (event: Event) => {
      if (!event.isTrusted || document.hidden || Date.now() - last.current < 60000) return;
      last.current = Date.now();
      void client.post('/activity', {event:'engaged', area}).catch(() => {});
    };
    const events = ['keydown','pointerdown','wheel','touchstart'];
    events.forEach(name => document.addEventListener(name, interact, {passive:true, capture:true}));
    return () => events.forEach(name => document.removeEventListener(name, interact, true));
  }, [area, session, uid]);

  useEffect(() => {
    if (!uid || !tracked) return;
    // Check at the server's deadline, including activity in another tab. Reads never extend it.
    let closed = false;
    let due = Infinity;
    let timer: number;
    const check = async () => {
      window.clearTimeout(timer);
      due = Infinity;
      let delay = 60000;
      try {
        const { data } = await client.get<{ remaining: number }>('/activity/session', {timeout: 8000});
        if (Number.isFinite(data.remaining)) delay = Math.max(1, data.remaining + 1) * 1000;
      } catch { /* The auth interceptor handles expired sessions. Network errors are transient. */ }
      due = Date.now() + delay;
      if (!closed) timer = window.setTimeout(check, delay);
    };
    const resume = () => {
      if (!document.hidden && Date.now() >= due) void check();
    };
    void check();
    document.addEventListener('visibilitychange', resume);
    return () => {
      closed = true;
      window.clearTimeout(timer);
      document.removeEventListener('visibilitychange', resume);
    };
  }, [tracked, session, uid]);
}
