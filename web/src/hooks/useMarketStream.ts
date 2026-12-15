import { useEffect, useRef, useState, useCallback, useMemo } from 'react';
import { marketApi } from '@/api/market';

export interface MarketTick {
  price: number;
  change_pct: number | null;
  /** Trade timestamp in ms (server-provided). 0 when unknown. */
  ts: number;
  /** Optional display name (when backend provides it). */
  name?: string;
  /** Optional market tag (when backend provides it). */
  market?: string;
}

export type MarketLatest = Record<string, MarketTick>;

export interface UseMarketStreamResult {
  latest: MarketLatest;
  isConnected: boolean;
  error: string | null;
  /** Manually force-reconnect (e.g. user pulled-to-refresh). */
  reconnect: () => void;
}

const MAX_BACKOFF_MS = 30_000;
const DEFAULT_BACKOFF_MS = 1_000;
const STREAM_PATH = '/stream/prices';

/**
 * Subscribe to a Server-Sent Events stream of latest daily prices for a set
 * of instrument codes. Reuses the same single SSE connection for the whole
 * list of symbols — the backend batches the snapshot and pushes it every
 * ~3 seconds as a JSON array of `{ code, price, change_pct, ... }` rows.
 *
 * The backend endpoint at `/api/v1/stream/prices` is currently unauthenticated
 * (public data), so no token needs to be passed via query string. If auth is
 * later added, append `&token=<jwt>` to the URL — EventSource does not
 * support custom headers.
 */
export function useMarketStream(codes: string[]): UseMarketStreamResult {
  const [latest, setLatest] = useState<MarketLatest>({});
  const [isConnected, setIsConnected] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Bump this counter to force a reconnect.
  const [reconnectNonce, setReconnectNonce] = useState(0);

  const esRef = useRef<EventSource | null>(null);
  const reconnectTimeoutRef = useRef<number | null>(null);
  const backoffRef = useRef(DEFAULT_BACKOFF_MS);
  const codeList = codes.filter(Boolean).join(',');
  // Reset quotes and connection state together on a subscription switch.
  const [previousList, setPreviousList] = useState(codeList);
  if (previousList !== codeList) {
    setPreviousList(codeList);
    setLatest({});
    setIsConnected(false);
    setError(null);
  }

  // Keep the fallback poll stable when ticks arrive.
  const isConnectedRef = useRef(false);
  const latestRef = useRef<MarketLatest>(latest);
  useEffect(() => {
    isConnectedRef.current = isConnected;
    latestRef.current = latest;
  }, [isConnected, latest]);

  const close = useCallback(() => {
    if (reconnectTimeoutRef.current !== null) {
      window.clearTimeout(reconnectTimeoutRef.current);
      reconnectTimeoutRef.current = null;
    }
    if (esRef.current) {
      esRef.current.close();
      esRef.current = null;
    }
  }, []);

  useEffect(() => {
    if (!codeList) return;

    let cancelled = false;

    const connect = () => {
      if (cancelled) return;
      close();

      const params = new URLSearchParams();
      // Backend accepts either `?codes=510300,159915` (single param, CSV)
      // or repeated `?codes=...&codes=...`. We use CSV to match what
      // usePriceStream already does.
      params.set('codes', codeList);
      const baseUrl = import.meta.env.VITE_API_BASE_URL || '/api/v1';
      const url = `${baseUrl}${STREAM_PATH}?${params.toString()}`;

      let es: EventSource;
      try {
        es = new EventSource(url);
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        setError(`无法建立 SSE 连接: ${msg}`);
        scheduleReconnect();
        return;
      }
      esRef.current = es;

      es.onopen = () => {
        if (cancelled) return;
        setIsConnected(true);
        setError(null);
        backoffRef.current = DEFAULT_BACKOFF_MS;
      };

      es.onmessage = (event) => {
        if (cancelled) return;
        try {
          const parsed: unknown = JSON.parse(event.data);
          // The backend wraps snapshots in an envelope: {"data": [...rows],
          // "unknown": [...]}. Unwrap it first; bare arrays / single-row
          // objects are still accepted for backwards compatibility.
          const envelope: unknown =
            parsed && typeof parsed === 'object' && !Array.isArray(parsed) && 'data' in parsed
              ? (parsed as { data?: unknown }).data
              : parsed;
          type Row = {
            code?: string;
            price?: number;
            change_pct?: number;
            timestamp?: number;
            name?: string;
            market?: string;
          };
          const rows: Row[] = Array.isArray(envelope)
            ? (envelope as Row[])
            : envelope && typeof envelope === 'object' && 'code' in envelope
              ? [envelope as Row]
              : [];

          if (rows.length === 0) return;
          setLatest((prev) => {
            const next: MarketLatest = { ...prev };
            for (const r of rows) {
              if (!r || typeof r.code !== 'string') continue;
              const code = r.code;
              const previous = prev[code];
              if (typeof r.price !== 'number') continue;
              next[code] = {
                price: r.price,
                change_pct:
                  typeof r.change_pct === 'number' ? r.change_pct : null,
                ts: typeof r.timestamp === 'number' ? r.timestamp : 0,
                name: r.name ?? previous?.name,
                market: r.market ?? previous?.market,
              };
            }
            return next;
          });
        } catch {
          // ignore malformed events
        }
      };

      es.addEventListener('error', (event) => {
        // EventSource fires onerror for any connection issue; we treat
        // anything in non-OPEN state as a hard disconnect and reconnect.
        if (cancelled) return;
        const evt = event as MessageEvent | Event;
        const data = (evt as MessageEvent).data;
        if (typeof data === 'string' && data) {
          try {
            const parsed = JSON.parse(data);
            if (parsed && typeof parsed.error === 'string') {
              setError(parsed.error);
            }
          } catch {
            // SSE keep-alive comments or empty error events
          }
        }
        // During native retries the connection moves to CONNECTING, not CLOSED.
        if (es.readyState !== EventSource.OPEN) setIsConnected(false);
        if (es.readyState === EventSource.CLOSED) {
          es.close();
          if (esRef.current === es) esRef.current = null;
          scheduleReconnect();
        }
      });
    };

    const scheduleReconnect = () => {
      if (cancelled) return;
      const delay = Math.min(backoffRef.current, MAX_BACKOFF_MS);
      reconnectTimeoutRef.current = window.setTimeout(() => {
        backoffRef.current = Math.min(backoffRef.current * 2, MAX_BACKOFF_MS);
        connect();
      }, delay);
    };

    connect();

    return () => {
      cancelled = true;
      close();
    };
  }, [codeList, close, reconnectNonce]);

  const reconnect = useCallback(() => {
    setIsConnected(false);
    backoffRef.current = DEFAULT_BACKOFF_MS;
    setReconnectNonce((n) => n + 1);
  }, []);

  // ── REST snapshot fallback ────────────────────────────────────────────
  // EventSource reports `isConnected` as soon as the HTTP stream opens, even
  // when the backend produces zero rows (e.g. an instrument-code format the
  // stream can't resolve). And a real network drop can wedge the stream for
  // up to MAX_BACKOFF_MS between retries. As a safety net we poll the REST
  // snapshot endpoint every 30s and merge any rows into `latest`, so the UI
  // still shows the last daily close even when the live stream is silent.
  useEffect(() => {
    if (!codeList) return;
    const validCodes = codeList.split(',');

    let cancelled = false;

    const poll = async () => {
      if (cancelled) return;
      try {
        const res = await marketApi.snapshot(validCodes);
        const rows = res.data?.items ?? [];
        if (cancelled || rows.length === 0) return;
        setLatest((prev) => {
          const next: MarketLatest = { ...prev };
          for (const r of rows) {
            if (!r || typeof r.etf_code !== 'string') continue;
            const code = r.etf_code;
            const previous = prev[code];
            if (typeof r.close !== 'number') continue;
            // An undated snapshot must not inherit an unrelated trade date.
            if (previous?.ts && previous.price === r.close && previous.change_pct === r.change_pct) continue;
            next[code] = {
              price: r.close,
              change_pct:
                typeof r.change_pct === 'number' ? r.change_pct : null,
              ts: 0,
              name: r.etf_name ?? previous?.name,
              market: previous?.market,
            };
          }
          return next;
        });
      } catch {
        // best-effort fallback — ignore failures
      }
    };

    // Prime the UI shortly after mount if the stream hasn't delivered data
    // yet, then keep a slow background poll running as a safety net.
    const initial = window.setTimeout(() => {
      if (!isConnectedRef.current || Object.keys(latestRef.current).length === 0) {
        void poll();
      }
    }, 2_000);
    const interval = window.setInterval(() => void poll(), 30_000);

    return () => {
      cancelled = true;
      window.clearTimeout(initial);
      window.clearInterval(interval);
    };
  }, [codeList]);

  return useMemo(
    () => ({ latest, isConnected, error, reconnect }),
    [latest, isConnected, error, reconnect]
  );
}
