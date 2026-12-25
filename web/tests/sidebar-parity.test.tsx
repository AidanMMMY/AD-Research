import { afterEach, it, expect } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { SidebarContent } from '@/components/AppLayout';
import { useAuthStore } from '@/stores/auth';

afterEach(() => {
  cleanup();
  useAuthStore.setState({user:null});
});

it.each(['user','admin'] as const)('keeps the same pages in both navigation modes for %s', async role => {
  useAuthStore.setState({user:{role, username:'tester', id:42}});
  const sidebar = (collapsed:boolean) => <MemoryRouter initialEntries={['/digest']}>
    <SidebarContent collapsed={collapsed} />
  </MemoryRouter>;
  const {container,rerender} = render(sidebar(false));
  expect(container.querySelectorAll('.ws-group a')).toHaveLength(12);
  const market = [...container.querySelectorAll('.ws-group')[1].querySelectorAll('a')].map(a => a.textContent);
  expect(market).toEqual(['全球速览','资金与板块','资讯']);
  expect(container.querySelector('.ws-group a[aria-current]')?.getAttribute('href')).toBe('/news');
  expect(container.querySelector('.ws-nav a[href="/digest"]')).toBeNull();
  expect(!!container.querySelector('a[href="/admin/users"]')).toBe(role==='admin');
  rerender(sidebar(true));
  expect(!!screen.queryByRole('button',{name:'平台管理'})).toBe(role==='admin');
  fireEvent.click(screen.getByRole('button',{name:'市场'}));
  await waitFor(() => expect(screen.getAllByRole('menuitem').map(el => el.textContent)).toEqual(market));
});

it.each(['admin','user'] as const)('retains every authorized menu page via tasks or explicit search for %s', async role => {
  const { workspaceGroups } = await import('@/navigation');
  const { menuRoutes } = await import('@/routes');
  const { filterPages } = await import('@/api/globalSearch');
  const admin = role === 'admin';
  useAuthStore.setState({user:{role,username:'tester',id:42}});
  const allowed = menuRoutes.filter(route => admin || !route.admin).map(route => route.path);
  const searchOnly = admin ? [] : ['/etl-status','/news/health'];
  const {container} = render(<MemoryRouter initialEntries={['/dashboard']}>
    <SidebarContent collapsed={false} />
  </MemoryRouter>);
  const reachable:string[] = [];
  const entries = [...container.querySelectorAll<HTMLAnchorElement>('.ws-nav a')];
  const tasks = workspaceGroups.flatMap(group => group.tasks);
  for (const entry of entries) {
    const task = tasks.find(t => t.paths.includes(entry.pathname))!;
    expect(task.label).toBe(entry.textContent);
    const pages = task.paths.filter(path => allowed.includes(path));
    expect(entry.pathname).toBe(pages[0]);
    reachable.push(...pages);
  }
  for (const path of searchOnly) {
    expect(filterPages(path,admin).map(p => p.path)).toContain(path);
  }
  expect([...reachable,...searchOnly].sort()).toEqual(allowed.sort());
});
