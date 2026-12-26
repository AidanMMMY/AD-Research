import { useLayoutEffect, useRef, type MouseEvent } from 'react';
import { useLocation, useNavigationType } from 'react-router-dom';

type Place = { scope: string; link: string; top: number; expanded: number[] };

// Keep only positions in this history entry. Never put excerpts or personal data in the URL.
export function useRadarReturn(scope: string | undefined) {
  const root = useRef<HTMLDivElement>(null);
  const navigation = useNavigationType();
  const { key } = useLocation();

  useLayoutEffect(() => {
    if (navigation !== 'POP' || !scope || !root.current) return;
    const place: Place | undefined = window.history.state?.radarPlace;
    if (place?.scope !== scope || !Array.isArray(place.expanded) || !Number.isFinite(place.top)) return;
    const page = root.current;
    const link = Array.from(page.querySelectorAll<HTMLAnchorElement>('a[data-radar-link]'))
      .find(a => a.dataset.radarLink === place.link);
    if (!link) return;
    page.querySelectorAll('details').forEach((el, index) => { el.open = place.expanded.includes(index); });
    const frame = requestAnimationFrame(() => {
      if (!link.isConnected) return;
      const offset = link.getBoundingClientRect().top - place.top;
      const parent = page.closest('.app-layout__content');
      if (parent && /auto|scroll/.test(getComputedStyle(parent).overflowY) && parent.scrollHeight > parent.clientHeight) {
        parent.scrollBy?.(0, offset);
      } else if (offset) window.scrollBy(0, offset);
      link.focus({ preventScroll: true });
    });
    return () => cancelAnimationFrame(frame);
  }, [navigation, scope, key]);

  function remember(event: MouseEvent<HTMLAnchorElement>) {
    if (!root.current || !scope || event.button !== 0 || event.altKey || event.metaKey ||
      event.ctrlKey || event.shiftKey || event.defaultPrevented) return;
    const { currentTarget } = event;
    const expanded: number[] = [];
    root.current.querySelectorAll('details').forEach((el, i) => { if (el.open) expanded.push(i); });
    const radarPlace = { scope, link: currentTarget.dataset.radarLink, top: currentTarget.getBoundingClientRect().top, expanded };
    window.history.replaceState({ ...window.history.state, radarPlace }, '');
  }

  return { root, remember };
}
