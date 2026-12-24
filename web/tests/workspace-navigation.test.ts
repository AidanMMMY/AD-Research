import { describe, it, expect, vi } from 'vitest';
import { returnPath } from '../src/utils/returnPath';
import { globalSearch } from '../src/api/globalSearch';

vi.mock('@/routes', () => ({ sidebarGroups: [], menuRoutes: [
  { path: '/scores', menu: { name: '排名' } },
  { path: '/admin/users', menu: { name: '用户管理' }, admin: true },
]}));
vi.mock('@/api/instrument', () => ({ instrumentApi: {
  list: vi.fn(async () => ({ data: { items: [{code:'510300.SH',name:'ETF'}] } })),
} }));
vi.mock('@/api/news', () => ({ newsApi: { list: vi.fn(async () => { throw new Error('unavailable'); }) } }));
describe('workspace navigation', () => {
  it('preserves internal links only', () => {
    expect(returnPath({ returnTo:'/digest?date=2026-12-16#notes' })).toBe('/digest?date=2026-12-16#notes');
    for (const returnTo of ['//example.com','/\\example.com','/login','https://example.com']) {
      expect(returnPath({returnTo})).toBe('/dashboard');
    }
  });
  it('filters privileged navigation even when idle', async () => {
    expect((await globalSearch('')).data.map(i => i.href)).toEqual(['/scores']);
    expect((await globalSearch('',true)).data).toHaveLength(2);
  });
  it('retains instrument matches if news fails', async () => {
    const result = await globalSearch('510300');
    expect(result.data[0].href).toBe('/instruments/510300.SH');
    expect(result.failures).toEqual(['资讯']);
  });
});
