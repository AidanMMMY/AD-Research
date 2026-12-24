import { useLayoutEffect } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useAuthStore } from '@/stores/auth';

// One pending visit, keyed to the history entry. No scroll state in shared URLs.
let visit: { key: string; session: number; code: string; top: number; left: number } | undefined;

export function useInstrumentLink(ready: boolean, templateId?: number) {
  const location = useLocation();
  const navigate = useNavigate();
  const session = useAuthStore(s => s.session);

  useLayoutEffect(() => {
    if (!ready || !visit || visit.key !== location.key || visit.session !== session) return;
    const saved = visit;
    const frame = requestAnimationFrame(() => {
      const content = document.querySelector<HTMLElement>('.app-layout__content');
      if (content) content.scrollTop = saved.top;
      const table = document.querySelector<HTMLElement>('.ant-table-content');
      if (table) table.scrollLeft = saved.left;
      const row = Array.from(document.querySelectorAll<HTMLElement>('[data-row-key]'))
        .find(item => item.dataset.rowKey === saved.code);
      row?.focus({ preventScroll: true });
      visit = undefined;
    });
    return () => cancelAnimationFrame(frame);
  }, [ready, location.key, session]);

  const href = (code: string) =>
    `/instruments/${encodeURIComponent(code)}${templateId ? `?template_id=${templateId}` : ''}`;
  const state = { fromList: location.pathname };
  const remember = (code: string) => {
    visit = {
      key: location.key, session, code,
      top: document.querySelector('.app-layout__content')?.scrollTop ?? 0,
      left: document.querySelector('.ant-table-content')?.scrollLeft ?? 0,
    };
  };
  const openInstrument = (code: string) => {
    remember(code);
    navigate(href(code), { state });
  };
  return { href, state, remember, openInstrument };
}
