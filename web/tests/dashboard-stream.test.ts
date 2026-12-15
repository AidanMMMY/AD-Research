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
  it('原生重连期间取消连接标识，降级快照不沿用旧行情日期或涨幅', async () => {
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
    expect(result.current.latest['510300.SH']).toMatchObject({ price: 4.22, ts: 0, change_pct: null });
    rerender(['SPY.US']);
    expect(stream.close).toHaveBeenCalledOnce();
    expect(result.current.latest).toEqual({});
    expect(result.current.isConnected).toBe(false);
  });
});
