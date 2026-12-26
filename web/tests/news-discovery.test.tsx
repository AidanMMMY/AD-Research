import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';
import Discovery from '@/pages/News/Discovery';

const get = vi.hoisted(() => vi.fn());
vi.mock('@/api/client', () => ({ default: { get } }));
afterEach(() => { cleanup(); vi.clearAllMocks(); });

it('distinguishes quiet feeds, rejected links, unreadable responses and old observations', async () => {
  const choose = vi.fn();
  const feed = (label: string, result: string, diagnostics?: Record<string, number>) => ({
    label, source: 'global_' + label, language: 'en', desk: 'culture',
    last: { at: '2026-12-26T22:00:00Z', result, found: result === 'saved' ? 2 : 0,
      written: result === 'saved' ? 1 : 0, diagnostics },
  });
  get.mockResolvedValue({ data: { feeds: [
    feed('quiet', 'no_recent_match', { sampled: 10, older: 9, undated: 1 }),
    feed('empty', 'no_recent_match', { empty_feed: 1 }),
    feed('origin', 'no_recent_match', { sampled: 1, origin_mismatch: 1 }),
    feed('broken', 'invalid_xml'),
    feed('legacy', 'no_recent_match'),
    feed('new', 'saved'),
    { ...feed('other', 'saved'), desk: 'policy' },
  ] } });
  render(<QueryClientProvider client={new QueryClient()}>
    <Discovery market="culture" selected="global_new" choose={choose} />
  </QueryClientProvider>);
  fireEvent.click(await screen.findByText(/本栏 6 个订阅 · 1 个上次有新增/));
  expect(screen.getByText(/12-27 06:00\s+早于窗口 9 · 无有效时间 1/)).toBeVisible();
  expect(screen.getByText(/订阅为空/)).toBeVisible();
  expect(screen.getByText(/订阅内容无法解析/)).toBeVisible();
  expect(screen.getByText(/无符合时间和来源条件/)).toBeVisible();
  expect(screen.getByText(/候选 2 条 · 新增 1 条/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: /链接来源不符 1/ }));
  expect(choose).toHaveBeenCalledWith('global_origin');
  fireEvent.click(screen.getByRole('button', { pressed: true }));
  expect(choose).toHaveBeenLastCalledWith(undefined);
  expect(get).toHaveBeenCalledTimes(1);
});
