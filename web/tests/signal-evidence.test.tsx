import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import SignalDetailDrawer from '@/components/SignalDetailDrawer';
import { signalDateSummary } from '@/utils/signalEvidence';
import type { Signal } from '@/types/signal';

const sample: Signal = {
  id: 1, strategy_id: 2, strategy_type: 'momentum', etf_code: 'BTC.US',
  trade_date: '2026-12-27', signal_type: 'HOLD', strength: 0,
  created_at: '2026-12-27T01:02:00Z',
};

beforeEach(() => {
  const getStyle = window.getComputedStyle.bind(window);
  vi.stubGlobal('getComputedStyle', (element: Element) => getStyle(element));
  vi.stubGlobal('matchMedia', () => ({
    matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {},
  }));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function show(signal: Signal) {
  render(<SignalDetailDrawer signal={signal} onClose={vi.fn()} />);
}

it('distinguishes input date, signal day and local creation time, with no win-rate claim', () => {
  show({ ...sample, extra_data: { as_of_date: '2026-12-26', stale: true, secret: 'private' } });
  expect(screen.getByText('2026-12-26')).toBeInTheDocument();
  expect(screen.getByText('2026-12-27')).toBeInTheDocument();
  expect(screen.getByText('2026-12-27 09:02')).toBeInTheDocument();
  expect(screen.getByText('0')).toBeInTheDocument();
  expect(screen.getByText(/早于信号日期/)).toBeInTheDocument();
  expect(screen.queryByText(/历史胜率统计生成|score_history|private/)).toBeNull();
});

it.each([null, '2026-02-30', 'invalid', {}, 0])('treats malformed evidence as unknown (%j)', value => {
  show({ ...sample, extra_data: { as_of_date: value, stale: true } });
  expect(screen.getByText(/未记录有效行情日期/)).toBeInTheDocument();
  expect(screen.queryByText(/早于信号日期/)).toBeNull();
});

it('flags a forward date and never substitutes creation time for a signal date', () => {
  show({ ...sample, extra_data: { as_of_date: '2026-12-28' } });
  expect(screen.getByText(/晚于信号日期/)).toBeInTheDocument();
  cleanup();
  show({ ...sample, trade_date: undefined });
  expect(screen.queryByText('2026-12-27')).toBeNull();
  expect(screen.getByText('2026-12-27 09:02')).toBeInTheDocument();
});

it('counts unknown dates separately from impossible look-ahead dates', () => {
  expect(signalDateSummary([sample])).toBe('信号日 2026-12-27 · 1 条日期不全');
  expect(signalDateSummary([{ ...sample, trade_date: undefined }])).toBe('信号日 未记录 · 1 条日期不全');
  expect(signalDateSummary([
    { ...sample, extra_data: { as_of_date: '2026-12-26' } },
    { ...sample, trade_date: '2026-12-26', extra_data: { as_of_date: '2026-12-27' } },
    sample,
  ])).toBe('信号日 2026-12-26 至 2026-12-27 · 1 条日期不全 · 1 条行情晚于信号日');
});
