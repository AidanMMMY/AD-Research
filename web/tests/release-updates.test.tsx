import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import ReleaseUpdates from '@/components/ReleaseUpdates';

afterEach(() => { cleanup(); vi.restoreAllMocks(); localStorage.clear(); });

function view(id = 7) {
  return render(<MemoryRouter>
    <ReleaseUpdates accountId={id} />
    <button type="button">其他工具</button>
  </MemoryRouter>);
}

it('never auto-opens and marks the opened edition per account', () => {
  const first = view();
  expect(screen.queryByRole('region')).toBeNull();
  expect(localStorage.length).toBe(0);
  fireEvent.click(screen.getByRole('button', {name:/未读/}));
  expect(localStorage.length).toBe(1);
  const key = localStorage.key(0)!;
  first.unmount();
  view(8).unmount();
  const second = view(7);
  expect(screen.getByRole('button', {name:'更新摘要'})).toHaveAttribute('aria-expanded','false');
  second.unmount();
  view(8);
  expect(screen.getByRole('button', {name:/未读/})).toBeVisible();
  cleanup();
  localStorage.removeItem(key);
  localStorage.setItem(key + '-older','1');
  view(7);
  expect(screen.getByRole('button', {name:/未读/})).toBeVisible();
});

it('supports closing, keyboard focus return and the published links even with blocked storage', () => {
  vi.spyOn(Storage.prototype,'setItem').mockImplementation(() => { throw new Error('blocked'); });
  view();
  const trigger = screen.getByRole('button', {name:/更新摘要/});
  fireEvent.click(trigger);
  expect(screen.getAllByRole('link').map(a=>a.getAttribute('href'))).toEqual([
    '/agent-forum', '/dashboard', '/digest',
  ]);
  screen.getAllByRole('link')[0].focus();
  fireEvent.keyDown(document,{key:'Escape'});
  expect(trigger).toHaveFocus();
  expect(screen.queryByRole('region')).toBeNull();
  fireEvent.click(trigger);
  fireEvent.click(screen.getByText(/收起/));
  expect(trigger).toHaveFocus();
  fireEvent.click(trigger);
  fireEvent.pointerDown(screen.getByText('其他工具'));
  expect(screen.queryByRole('region')).toBeNull();
});

it('expands past editions in order without duplicating the roll-forward cards or changing read state', () => {
  view();
  const trigger = screen.getByRole('button', { name: /更新摘要/ });
  fireEvent.click(trigger);
  const more = screen.getByRole('button', { name: /查看历史更新.*9 期/ });
  expect(more).toHaveAttribute('aria-expanded', 'false');
  expect(screen.queryByText('选一段指数走势细看')).toBeNull();
  fireEvent.click(more);
  expect(more).toHaveAttribute('aria-expanded', 'true');
  expect(screen.getAllByRole('listitem').map(item => item.querySelector('span')?.textContent))
    .toEqual(['第 2 版', '第 1 版', '第 3 版', '第 2 版', '第 1 版', '第 4 版', '第 3 版', '第 2 版', '第 1 版']);
  expect(screen.getAllByRole('link').slice(3).map(a => a.getAttribute('href'))).toEqual([
    '/intelligence', '/discovery-editions', '/agent-forum',
    '/favorites', '/paper-trading', '/screen', '/research-reports',
    '/agent-forum', '/research-reports', '/agent-forum', '/digest?view=radar', '/research-reports', '/paper-trading',
    '/fund-flow?tab=sector', '/digest?view=experts', '/news?market=opinion',
    '/cninfo-reports?peers=auto-2025', '/digest?view=radar', '/news?language=en',
    '/news?market=world', '/cninfo-reports?peers=liquor-2025', '/global/global_nasdaq?range=ALL',
  ]);
  expect(localStorage.length).toBe(1);
  fireEvent.click(more);
  expect(screen.getAllByRole('link')).toHaveLength(3);
  fireEvent.click(more);
  fireEvent.click(screen.getByText('选一段指数走势细看'));
  expect(trigger).toHaveAttribute('aria-expanded', 'false');
  fireEvent.click(trigger);
  expect(screen.getByRole('button', { name:/查看历史更新/ })).toHaveAttribute('aria-expanded','false');
});

it('keeps a pressed history link mounted across WebKit focus changes', () => {
  view();
  fireEvent.click(screen.getByRole('button', { name: /更新摘要/ }));
  fireEvent.click(screen.getByRole('button', { name:/查看历史更新/ }));
  const link = screen.getByText('查看纳指走势', { exact: false });
  fireEvent.pointerDown(link);
  fireEvent.focusIn(screen.getByText('其他工具'));
  expect(link).toBeVisible();
  fireEvent.pointerUp(link);
  fireEvent.focusIn(screen.getByText('其他工具'));
  expect(screen.queryByRole('region')).toBeNull();
});
