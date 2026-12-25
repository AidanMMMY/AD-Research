import { useLocation, useSearchParams } from 'react-router-dom';

type Fields = Record<string, string | number | null | undefined>;

export function marketParams(current: URLSearchParams, fields: Fields) {
  const next = new URLSearchParams(current);
  for (const [key, value] of Object.entries(fields)) {
    if (value == null || value === '') next.delete(key);
    else next.set(key, String(value));
  }
  return next;
}

/** Update dependent filters and page number together. Preserve the entry's return path. */
export function useMarketQuery() {
  const [params, setParams] = useSearchParams();
  const { state } = useLocation();
  function update(fields: Fields, push = false) {
    setParams(marketParams(params, fields), { replace: !push, state });
  }
  function choice<T extends string>(key: string, allowed: readonly T[], fallback: T): T {
    return allowed.find(v => v === params.get(key)) ?? fallback;
  }
  function positive(key: string, fallback = 1, max = 100000) {
    const n = Number(params.get(key));
    return Number.isInteger(n) && n > 0 && n <= max ? n : fallback;
  }
  return { params, update, choice, positive };
}
