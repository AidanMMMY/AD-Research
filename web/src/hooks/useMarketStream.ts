import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { marketApi } from '@/api/market';
import type { MarketSnapshotItem } from '@/types/instrument';

export interface MarketTick {
  price: number;
  change_pct: number | null;
  /** Trade timestamp in ms. Never substitute the response arrival time. */
  ts: number;
  source: 'sse' | 'rest';
  name?: string;
  market?: string;
}

export type MarketLatest = Record<string, MarketTick>;

export interface UseMarketStreamResult {
  latest: MarketLatest;
  isConnected: boolean;
  error: string | null;
  reconnect: () => void;
}

const MAX_BACKOFF_MS = 30_000;
const STREAM_TIMEOUT_MS = 15_000; // Five missed 3s server snapshots.
const FALLBACK_INTERVAL_MS = 30_000;

interface QuoteRow {
  code: string;
  price?: number | null;
  change_pct?: number | null;
  timestamp?: number;
  trade_date?: string;
  name?: string | null;
  market?: string;
}

function snapshotRow(row: MarketSnapshotItem & { trade_date?: string; timestamp?: number }): QuoteRow {
  return {
    code: row.etf_code, price: row.close, name: row.etf_name, change_pct: row.change_pct,
    timestamp: row.timestamp, trade_date: row.trade_date,
  };
}

function quoteTime(row: QuoteRow) {
  if (row.timestamp && row.timestamp > 0 && Number.isFinite(new Date(row.timestamp).getTime())) {
    return row.timestamp;
  }
  if (!row.trade_date || !/^\d{4}-\d{2}-\d{2}$/.test(row.trade_date)) return 0;
  const ts = Date.parse(row.trade_date);
  return ts > 0 && new Date(ts).toISOString().startsWith(row.trade_date) ? ts : 0;
}

function parseMessage(message: string): QuoteRow[] {
  const parsed = JSON.parse(message);
  const data = parsed?.data ?? parsed;
  return Array.isArray(data) ? data : [data];
}

/** A daily close may be repeated for hours. Only use arrival time to detect a stalled stream. */
export function useMarketStream(codes: string[]): UseMarketStreamResult {
  const [latest, setLatest] = useState<MarketLatest>({});
  const [isConnected, setIsConnected] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reconnectNonce, setReconnectNonce] = useState(0);
  const codeList = [...new Set(codes.filter(Boolean))].join(',');
  const [previousList, setPreviousList] = useState(codeList);
  const cache = useRef({ codeList, latest });

  if (previousList !== codeList) {
    setPreviousList(codeList);
    setLatest({});
    setIsConnected(false);
    setError(null);
  }

  useEffect(() => {
    if (cache.current.codeList !== codeList) cache.current = { codeList, latest: {} };
    if (!codeList) return;

    const requested = new Set(codeList.split(','));
    const received = new Map<string, number>();
    const lastPoll = new Map<string, number>();
    const baseUrl = import.meta.env.VITE_API_BASE_URL || '/api/v1';
    const url = `${baseUrl}/stream/prices?${new URLSearchParams({ codes: codeList })}`;
    let stream: EventSource | undefined;
    let retryTimer: number | undefined;
    let backoff = 1_000;
    let cancelled = false;
    let polling = false;
    let lastMessage = Date.now();

    const merge = (rows: QuoteRow[], source: MarketTick['source']) => {
      if (cancelled) return;
      const next = { ...cache.current.latest };
      let changed = false;
      let accepted = false;
      for (const row of rows) {
        if (typeof row?.code !== 'string' || typeof row.price !== 'number' ||
            !Number.isFinite(row.price) || row.price <= 0) continue;
        const ts = quoteTime(row);
        // The stream may resolve a bare symbol to a market-qualified code.
        const bare = row.code.replace(/\.(SH|SZ|SS|BJ|US|HK|JP)$/i, '');
        const keys = bare === row.code ? [row.code] : [row.code, bare];
        for (const code of keys) {
          if (!requested.has(code)) continue;
          const previous = next[code];
          if (previous && (ts < previous.ts ||
              (ts === previous.ts && source === 'rest' && previous.source === 'sse'))) continue;
          accepted = true;
          if (source === 'sse') received.set(code, Date.now());
          const tick: MarketTick = {
            price: row.price,
            change_pct: typeof row.change_pct === 'number' && Number.isFinite(row.change_pct)
              ? row.change_pct : null,
            ts, source, name: row.name ?? previous?.name, market: row.market ?? previous?.market,
          };
          if (previous && previous.price === tick.price && previous.change_pct === tick.change_pct &&
              previous.source === source && previous.ts === ts && previous.name === tick.name &&
              previous.market === tick.market) continue;
          next[code] = tick;
          changed = true;
        }
      }
      if (accepted && source === 'sse') {
        lastMessage = Date.now();
        setIsConnected(true);
        setError(null);
        backoff = 1_000;
      }
      if (changed) {
        cache.current.latest = next;
        setLatest(next);
      }
    };

    const pollMissing = async () => {
      if (cancelled || polling) return;
      const now = Date.now();
      const missing = [...requested].filter(code =>
        now - (received.get(code) ?? -Infinity) >= STREAM_TIMEOUT_MS &&
        now - (lastPoll.get(code) ?? -Infinity) >= FALLBACK_INTERVAL_MS);
      if (!missing.length) return;
      polling = true;
      missing.forEach(code => lastPoll.set(code, now));
      try {
        const { data } = await marketApi.snapshot(missing);
        if (!cancelled) merge((data?.items ?? []).map(snapshotRow), 'rest');
      } catch {
        if (!cancelled && !received.size) setError('行情快照读取失败');
      } finally {
        polling = false;
      }
    };

    const retry = () => {
      if (cancelled || retryTimer != null) return;
      retryTimer = window.setTimeout(() => {
        retryTimer = undefined;
        connect();
      }, backoff);
      backoff = Math.min(backoff * 2, MAX_BACKOFF_MS);
    };

    function connect() {
      if (cancelled) return;
      let es: EventSource;
      try {
        es = new EventSource(url);
      } catch {
        setError('无法建立行情连接');
        retry();
        return;
      }
      stream = es;
      es.onopen = () => {
        if (cancelled || stream !== es) return;
        lastMessage = Date.now();
      };
      es.onmessage = event => {
        if (cancelled || stream !== es) return;
        try {
          merge(parseMessage(event.data), 'sse');
        } catch {
          // Malformed messages must not postpone the fallback timer.
        }
      };
      es.addEventListener('error', () => {
        if (cancelled || stream !== es) return;
        setIsConnected(false);
        setError('行情推送中断');
        received.clear();
        void pollMissing();
        // Native EventSource retries CONNECTING on its own.
        if (es.readyState === EventSource.CLOSED) {
          es.close();
          stream = undefined;
          retry();
        }
      });
    }

    connect();
    const initial = window.setTimeout(() => void pollMissing(), 2_000);
    const watchdog = window.setInterval(() => {
      if (Date.now() - lastMessage >= STREAM_TIMEOUT_MS) {
        setIsConnected(false);
        setError('行情推送超时');
      }
      void pollMissing();
    }, 5_000);

    return () => {
      cancelled = true;
      stream?.close();
      window.clearTimeout(initial);
      window.clearInterval(watchdog);
      window.clearTimeout(retryTimer);
    };
  }, [codeList, reconnectNonce]);

  const reconnect = useCallback(() => {
    setIsConnected(false);
    setError(null);
    setReconnectNonce(n => n + 1);
  }, []);

  return useMemo(
    () => ({ latest, isConnected, error, reconnect }),
    [latest, isConnected, error, reconnect]
  );
}
