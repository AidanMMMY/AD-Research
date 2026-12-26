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
  expect(screen.getByRole('button', {name:'最近更新'})).toHaveAttribute('aria-expanded','false');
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
  const trigger = screen.getByRole('button', {name:/最近更新/});
  fireEvent.click(trigger);
  expect(screen.getAllByRole('link').map(a=>a.getAttribute('href'))).toEqual([
    '/digest?view=radar', '/news?language=en', '/news?market=world', '/cninfo-reports?peers=liquor-2025', '/global/global_nasdaq?range=ALL',
  ]);
  screen.getAllByRole('link')[1].focus();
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
