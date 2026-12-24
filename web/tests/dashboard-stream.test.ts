import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useMarketStream } from '@/hooks/useMarketStream';
import { marketApi } from '@/api/market';

class TestStream extends EventTarget {
  static OPEN = 1;
  static CLOSED = 2;
  static current: TestStream;
  readyState = 0;
  onopen?: () => void;
  onmessage?: (event: MessageEvent) => void;
  close = vi.fn();
  constructor() {
    super();
    TestStream.current = this;
  }
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('首页行情状态', () => {
  it('原生重连期间取消连接标识，无日期快照不能覆盖已有日期的行情', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('EventSource', TestStream);
    vi.spyOn(marketApi, 'snapshot').mockResolvedValue({
      data: { items: [{ etf_code: '510300.SH', close: 4.22 }], count: 1 },
    } as Awaited<ReturnType<typeof marketApi.snapshot>>);
    const { result, rerender } = renderHook((codes: string[]) => useMarketStream(codes), {
      initialProps: ['510300.SH'],
    });
    const stream = TestStream.current;
    act(() => {
      stream.readyState = TestStream.OPEN;
      stream.onopen?.();
      stream.onmessage?.(new MessageEvent('message', {
        data: JSON.stringify({ data: [
          { code: '510300.SH', timestamp: 1700000000000, price: 4.1, change_pct: 0.5 },
        ] }),
      }));
    });
    expect(result.current.isConnected).toBe(true);
    expect(result.current.latest['510300.SH'].ts).toBe(1700000000000);
    act(() => {
      stream.readyState = 0;
      stream.dispatchEvent(new Event('error'));
    });
    expect(result.current.isConnected).toBe(false);
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    expect(result.current.latest['510300.SH']).toMatchObject({ price: 4.1, ts: 1700000000000, change_pct: 0.5, source: 'sse' });
    rerender(['SPY.US']);
    expect(stream.close).toHaveBeenCalledOnce();
    expect(result.current.latest).toEqual({});
    expect(result.current.isConnected).toBe(false);
  });
});

function subscribe(codes = ['AAA.US']) {
  vi.useFakeTimers();
  vi.stubGlobal('EventSource', TestStream);
  const hook = renderHook((values: string[]) => useMarketStream(values), { initialProps: codes });
  const stream = TestStream.current;
  act(() => {
    stream.readyState = TestStream.OPEN;
    stream.onopen?.();
  });
  const send = (code: string, price: number, timestamp: number) => act(() => {
    stream.onmessage?.(new MessageEvent('message', {
      data: JSON.stringify({ data: [{ code, price, timestamp }] }),
    }));
  });
  return { ...hook, send, stream };
}

const monday = Date.parse('2026-12-21T00:00:00Z');
const tuesday = Date.parse('2026-12-22T00:00:00Z');

it('skips REST for active SSE symbols and only polls a missing code after the initial grace period', async () => {
  const snapshot = vi.spyOn(marketApi, 'snapshot').mockResolvedValue({
    data: { items: [{ etf_code: 'BBB.US', close: 112, trade_date: '2026-12-21' }], count: 1 },
  } as Awaited<ReturnType<typeof marketApi.snapshot>>);
  const { send, result } = subscribe(['510300', 'BBB.US']);
  send('510300.SH', 4.28, monday);
  await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
  expect(snapshot).toHaveBeenCalledWith(['BBB.US']);
  expect(result.current.latest['BBB.US']).toMatchObject({ price: 112, source: 'rest', ts: monday });
  for (let i = 0; i < 15; i++) {
    send('510300.SH', 4.28, monday);
    send('BBB.US', 121, tuesday);
    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
  }
  expect(snapshot).toHaveBeenCalledTimes(1);
  expect(result.current.latest['BBB.US']).toMatchObject({ price: 121, source: 'sse', ts: tuesday });
});

it('falls back on a silent stream and never regresses when an old or zero SSE quote arrives', async () => {
  vi.spyOn(marketApi, 'snapshot').mockResolvedValue({
    data: { items: [{ etf_code: 'AAA.US', close: 115, trade_date: '2026-12-22' }], count: 1 },
  } as Awaited<ReturnType<typeof marketApi.snapshot>>);
  const { send, result } = subscribe();
  send('AAA.US', 100, monday);
  await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
  expect(result.current.isConnected).toBe(false);
  expect(result.current.latest['AAA.US']).toMatchObject({ price: 115, source: 'rest', ts: tuesday });
  send('AAA.US', 105, monday);
  send('AAA.US', 0, tuesday);
  expect(result.current.latest['AAA.US'].price).toBe(115);
  send('AAA.US', 114, tuesday);
  expect(result.current.isConnected).toBe(true);
  expect(result.current.latest['AAA.US']).toMatchObject({ price: 114, source: 'sse', ts: tuesday });
});

it('keeps a recovered SSE close when a delayed REST response arrives for the same day', async () => {
  type Response = Awaited<ReturnType<typeof marketApi.snapshot>>;
  let resolve!: (response: Response) => void;
  vi.spyOn(marketApi, 'snapshot').mockImplementation(() => new Promise<Response>(done => { resolve = done; }));
  const { send, result } = subscribe();
  await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
  send('AAA.US', 101, monday);
  await act(async () => {
    resolve({ data: { items: [{ etf_code: 'AAA.US', close: 99, trade_date: '2026-12-21' }], count: 1 } } as Response);
  });
  expect(result.current.latest['AAA.US']).toMatchObject({ price: 101, ts: monday, source: 'sse' });
});

it('can initialize an undated fallback without fabricating a quote time or a return', async () => {
  vi.spyOn(marketApi, 'snapshot').mockResolvedValue({
    data: { items: [{ etf_code: 'AAA.US', close: 114 }], count: 1 },
  } as Awaited<ReturnType<typeof marketApi.snapshot>>);
  const { result } = subscribe();
  await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
  expect(result.current.latest['AAA.US']).toMatchObject({ price: 114, change_pct: null, ts: 0, source: 'rest' });
});
