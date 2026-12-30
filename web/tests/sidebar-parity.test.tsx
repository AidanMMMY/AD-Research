import { afterEach, it, expect } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { SidebarContent, SectionLinks } from '@/components/AppLayout';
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
  expect(container.querySelectorAll('.ws-group a')).toHaveLength(13);
  const market = [...container.querySelectorAll('.ws-group')[1].querySelectorAll('a')].map(a => a.textContent);
  expect(market).toEqual(['全球速览','资金与板块','情报中心']);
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

it('keeps page destinations as links with a current page, keyboard focus and URL state', () => {
  render(<MemoryRouter initialEntries={['/digest?date=2026-12-25#news']}>
    <SectionLinks admin={false} />
  </MemoryRouter>);
  const links = screen.getAllByRole('link');
  expect(links).toHaveLength(7);
  expect(links[2]).toHaveAttribute('href','/deep-reading');
  expect(links[2]).toHaveAccessibleName(/深度阅读/);
  expect(screen.queryByRole('tab')).toBeNull();
  expect(links[3]).toHaveAttribute('aria-current','page');
  expect(links[3]).toHaveAttribute('href','/digest?date=2026-12-25#news');
  links[3].focus();
  for (const [key, index] of [['End',6],['ArrowLeft',5],['Home',0],['ArrowRight',1]] as const) {
    fireEvent.keyDown(document.activeElement!, {key});
    expect(links[index]).toHaveFocus();
  }
});

it.each(['/news/9558373','/admin/users','/global/global_sp500','/dashboard'])(
  'omits duplicate or unauthorized navigation on %s', path => {
    render(<MemoryRouter initialEntries={[path]}><SectionLinks admin={false}/></MemoryRouter>);
    expect(screen.queryByRole('navigation')).toBeNull();
  }
);

it('preserves the comparison set between sibling views', () => {
  render(<MemoryRouter initialEntries={['/comparison?codes=A.US,B.US&view=table']}>
    <SectionLinks admin={false} />
  </MemoryRouter>);
  expect(screen.getAllByRole('link')[1]).toHaveAttribute('href','/correlation?codes=A.US%2CB.US');
});

it('keeps detail and sibling routes within the parent canvas', async () => {
  const {workspaceProfile} = await import('@/navigation');
  expect(['/news','/news/9558373','/news/health','/digest','/global','/global/global_sp500',
    '/instruments','/instruments/AAPL.US','/admin/users','/learning'].map(workspaceProfile)).toEqual([
    'wire','wire','table','wire','markets','markets','table','table','table','focused',
  ]);
});

it('never changes the owning sidebar task via a section link, including a trailing slash', async () => {
  const { workspaceGroups, taskFor } = await import('@/navigation');
  for (const group of workspaceGroups) for (const task of group.tasks) for (const path of task.paths) {
    const { container, unmount } = render(<MemoryRouter initialEntries={[path+'/']}>
      <SectionLinks admin />
    </MemoryRouter>);
    expect(taskFor(path + '/')?.task).toBe(task);
    const links = Array.from(container.querySelectorAll('a'));
    expect(links.length, path).toBe(task.paths.length > 1 ? task.paths.length : 0);
    for (const link of links) expect(taskFor(link.pathname)?.task, path).toBe(task);
    if (links.length) expect(container.querySelector('[aria-current]')).toHaveAttribute('href', path+'/');
    unmount();
  }
});
