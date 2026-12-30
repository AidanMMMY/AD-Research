import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import ReleaseUpdates from '@/components/ReleaseUpdates';
import {releaseHistory, releaseNotes} from '@/components/releaseNotes';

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
  expect(screen.getAllByRole('link').map(a=>a.getAttribute('href'))).toEqual(
    releaseNotes.items.map(item => item.to)
  );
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
  const more = screen.getByRole('button', { name: new RegExp('查看历史更新.*'+releaseHistory.length+' 期') });
  expect(more).toHaveAttribute('aria-expanded', 'false');
  expect(screen.queryByText('选一段指数走势细看')).toBeNull();
  fireEvent.click(more);
  expect(more).toHaveAttribute('aria-expanded', 'true');
  const history = screen.getAllByRole('listitem');
  expect(history.map(item=>item.querySelector('time')?.getAttribute('datetime')))
    .toEqual(releaseHistory.map(edition=>edition.date));
  expect(history.map(item=>item.querySelector('span')?.textContent))
    .toEqual(releaseHistory.map(edition=>'第 '+edition.id.split('.')[1]+' 版'));
  expect(screen.getAllByRole('link').slice(releaseNotes.items.length).map(a => a.getAttribute('href')))
    .toEqual(releaseHistory.flatMap(edition => edition.items.map(item => item.to)));
  expect(localStorage.length).toBe(1);
  fireEvent.click(more);
  expect(screen.getAllByRole('link')).toHaveLength(releaseNotes.items.length);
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

it('keeps the release manifest ordered, complete and safe for the weekly email',()=>{
  const all = [releaseNotes,...releaseHistory];
  const ids = all.map(e=>e.id);
  expect(new Set(ids).size).toBe(ids.length);
  expect(ids).toEqual([...ids].sort((a,b)=>b.localeCompare(a,'en',{numeric:true})));
  for (const edition of all) {
    expect(edition.id).toMatch(/^\d{4}-\d{2}-\d{2}\.[1-9]\d*$/);
    expect(edition.id.split('.')[0]).toBe(edition.date);
    expect(new Date(edition.date).toISOString().slice(0,10)).toBe(edition.date);
    expect(edition.items.length).toBeGreaterThan(0);
    expect(new Set(edition.items.map(row=>row.to)).size).toBe(edition.items.length);
    for(const row of edition.items) {
      expect(row.to).toMatch(/^\/(?!\/)[^\s\\\p{C}]+$/u);
      expect(new URL(row.to,'https://example.org').origin).toBe('https://example.org');
      expect(row.title.trim() && row.description.trim() && row.action.trim()).toBeTruthy();
    }
  }
});

it('keeps the six December 30 journeys with their evidence anchors and prior issues',()=>{
  const all = [releaseNotes,...releaseHistory];
  const ids = all.map(e=>e.id);
  const dec30=all.filter(e=>e.date==='2026-12-30').flatMap(e=>e.items.map(row=>row.to));
  expect(dec30).toEqual(expect.arrayContaining([
    '/intelligence?view=ai-chain', '/intelligence?view=ai-chain&aiAsOf=2026-12-05#ai-transmission',
    '/cninfo-reports?peers=liquor-2025#cash-question', '/news/9668126?check=1',
    '/discovery-editions', '/research-reports',
  ]));
  expect(ids).toEqual(expect.arrayContaining(['2026-12-29.3','2026-12-27.1']));
});

it('an older edition being read does not hide the new dot, including the weekly history link',()=>{
  localStorage.setItem('alloy:updates:7:2026-12-29.3','1');
  view().unmount();
  expect(localStorage.length).toBe(1);
  view();
  fireEvent.click(screen.getByRole('button',{name:/更新摘要，有未读/}));
  expect(localStorage.getItem('alloy:updates:7:'+releaseNotes.id)).toBe('1');
  cleanup();
  render(<MemoryRouter initialEntries={['/learning?updates=all']}><ReleaseUpdates accountId={7}/></MemoryRouter>);
  expect(screen.getByRole('button',{name:/收起历史更新/})).toHaveAttribute('aria-expanded','true');
  expect(screen.getAllByRole('link')).toHaveLength([releaseNotes,...releaseHistory].flatMap(e=>e.items).length);
});
