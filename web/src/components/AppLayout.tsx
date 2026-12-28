import ReleaseUpdates from './ReleaseUpdates';
import React, { useState, useRef, useMemo, useEffect } from 'react';
import { useNavigate, useLocation, Link, Outlet } from 'react-router-dom';
import { Dropdown, Drawer, Segmented, Switch, Tooltip, message } from 'antd';
import {
  LogoutOutlined,
  DashboardOutlined,
  OrderedListOutlined,
  FilterOutlined,
  AppstoreOutlined,
  TrophyOutlined,
  FileTextOutlined,
  ApartmentOutlined,
  LineChartOutlined,
  BarChartOutlined,
  ScanOutlined,
  NotificationOutlined,
  SettingOutlined,
  ExperimentOutlined,
  ThunderboltOutlined,
  ApiOutlined,
  TeamOutlined,
  ReadOutlined,
  HeartOutlined,
  RobotOutlined,
  CloudServerOutlined,
  GoldOutlined,
  DollarOutlined,
  MonitorOutlined,
  BookOutlined,
  CalendarOutlined,
  ClockCircleOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  MenuOutlined,
  HomeOutlined,
  RightOutlined,
  LeftOutlined,
  DownOutlined,
  BankOutlined,
  FundOutlined,
  FireOutlined,
  FilePdfOutlined,
  BlockOutlined,
  SunOutlined,
  MoonOutlined,
  DesktopOutlined,
  BulbOutlined,
  CompassOutlined,
  FundProjectionScreenOutlined,
  BellOutlined,
  ToolOutlined,
  SafetyCertificateOutlined,
  WalletOutlined,
  StarOutlined,
  SmileOutlined,
  SearchOutlined,
} from '@ant-design/icons';
import AccountProfile from './AccountProfile';
import { useAuthStore } from '@/stores/auth';
import { useSettingsStore } from '@/stores/settings';
import { menuRoutes } from '@/routes';
import { workspaceGroups, taskFor, relatedPath, sectionTitles, workspaceProfile } from '@/navigation';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { useTheme, type Theme } from '@/hooks/useTheme';
import { useWorkspaceActivity } from '@/hooks/useWorkspaceActivity';
import { useFocusRestore } from '@/hooks/useFocusRestore';
import OnboardingTour from '@/components/OnboardingTour';
import PerformanceIndicator from '@/components/PerformanceIndicator';
import CommandPalette from '@/components/CommandPalette';
import AIChatSheet from '@/pages/AIChat/AIChatSheet';
import { useAIChatSheetStore } from '@/pages/AIChat/aiChatSheetStore';
import AlloyMark from './AlloyMark';
import './AppLayout.css';
import './workspace-canvas.css';

const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform);

const DYNAMIC_SEGMENTS: Record<string, string> = {
  instruments: '标的详情',
  stocks: '个股详情',
  crypto: '数字币详情',
  pools: '组合详情',
  etfs: 'ETF持仓',
  backtests: '回测详情',
};

const iconMap: Record<string, React.ComponentType> = {
  DashboardOutlined,
  OrderedListOutlined,
  FilterOutlined,
  AppstoreOutlined,
  TrophyOutlined,
  FileTextOutlined,
  ApartmentOutlined,
  LineChartOutlined,
  BarChartOutlined,
  ScanOutlined,
  NotificationOutlined,
  SettingOutlined,
  ExperimentOutlined,
  ThunderboltOutlined,
  TeamOutlined,
  ApiOutlined,
  ReadOutlined,
  HeartOutlined,
  RobotOutlined,
  CloudServerOutlined,
  GoldOutlined,
  DollarOutlined,
  MonitorOutlined,
  BookOutlined,
  CalendarOutlined,
  ClockCircleOutlined,
  BankOutlined,
  FundOutlined,
  FireOutlined,
  FilePdfOutlined,
  BlockOutlined,
  HomeOutlined,
  CompassOutlined,
  FundProjectionScreenOutlined,
  BellOutlined,
  ToolOutlined,
  SafetyCertificateOutlined,
  WalletOutlined,
  BulbOutlined,
  StarOutlined,
  SmileOutlined,
};



/**
 * Notify chart-color cache subscribers (chartColors.ts) and the antd theme
 * listener (main.tsx) that CSS variables on <html> may have changed.
 * Both listeners are installed on `document`, and the antd listener reads
 * `event.detail` as the resolved theme — so we dispatch a CustomEvent on
 * `document` with the current `data-theme` value as detail.
 */
function dispatchThemeChange() {
  if (typeof document === 'undefined') return;
  const resolved = document.documentElement.getAttribute('data-theme') || 'dark';
  document.dispatchEvent(new CustomEvent('themechange', { detail: resolved }));
}

const routesByPath = new Map(menuRoutes.map(route => [route.path, route]));
const labelFor = (path: string) => sectionTitles[path] || routesByPath.get(path)?.menu?.label || routesByPath.get(path)?.menu?.name || path;
function canOpen(path: string, admin: boolean) {
  const route = routesByPath.get(path);
  return !!route && (!route.admin || admin);
}

export function SectionLinks({ admin }: { admin: boolean }) {
  const location = useLocation();
  const section = taskFor(location.pathname);
  const strip = useRef<HTMLDivElement>(null);
  const [edges, setEdges] = useState({before:false, after:false});
  // Independent research entries remain one keyboard-accessible peer group.
  const researchPeers = ['/research-reports','/agent-forum'];
  const siblings = section && researchPeers.includes(section.path) ? researchPeers : section?.task.paths;
  const paths = siblings?.filter(path => canOpen(path, admin)) ?? [];
  const visible = section?.path === location.pathname && paths.length >= 2;

  React.useLayoutEffect(() => {
    const el = strip.current;
    if (!visible || !el) return;
    const measure = () => {
      const before = el.scrollLeft > 1;
      const after = el.scrollLeft + el.clientWidth < el.scrollWidth - 1;
      setEdges(old => old.before === before && old.after === after ? old : {before, after});
    };
    const reveal = () => {
      const current = el.querySelector<HTMLElement>('a[aria-current]');
      if (current) el.scrollLeft = current.offsetLeft - (el.clientWidth - current.offsetWidth) / 2;
      measure();
    };
    reveal();
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(reveal);
    observer?.observe(el);
    el.addEventListener('scroll', measure, {passive:true});
    return () => {
      observer?.disconnect();
      el.removeEventListener('scroll', measure);
    };
  }, [visible, location.pathname, admin]);

  if (!visible || !section) return null;
  const move = (step: number) => {
    const el = strip.current;
    if (el) el.scrollBy({left:step * el.clientWidth * .75});
  };
  const keyboard = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.ctrlKey || e.metaKey || e.altKey || e.shiftKey) return;
    const links = Array.from(e.currentTarget.querySelectorAll('a'));
    const index = links.indexOf(e.target as HTMLAnchorElement);
    if (index < 0) return;
    const next = {ArrowLeft:index-1, ArrowRight:index+1, Home:0, End:links.length-1}[e.key];
    if (next === undefined) return;
    e.preventDefault();
    const target = links[Math.min(Math.max(0, next), links.length-1)];
    target.focus({preventScroll:true});
  };
  return <nav className="ws-sections" aria-label={section.task.label + '相关页面'}>
    <div className="ws-section-strip" ref={strip} onKeyDownCapture={keyboard}
      onFocusCapture={e => {
        const el = e.currentTarget;
        const link = e.target.closest('a');
        if (!link || el.clientWidth >= el.scrollWidth) return;
        const inset = 36;
        if (link.offsetLeft < el.scrollLeft + inset ||
          link.offsetLeft + link.offsetWidth > el.scrollLeft + el.clientWidth - inset) {
          el.scrollLeft = link.offsetLeft - (el.clientWidth - link.offsetWidth) / 2;
        }
      }}>
      {paths.map(path => {
        const Icon = iconMap[routesByPath.get(path)?.menu?.icon || ''];
        return <Link key={path} aria-current={path === section.path ? 'page' : undefined}
          to={path === section.path ? location : relatedPath(path, location.pathname, new URLSearchParams(location.search))}>
          {Icon && <span className="ws-section-icon" aria-hidden="true"><Icon /></span>}
          {labelFor(path)}
        </Link>;
      })}
    </div>
    {edges.before && <button type="button" className="ws-prev" aria-label="向左查看更多页面" onClick={() => move(-1)}><LeftOutlined /></button>}
    {edges.after && <button type="button" className="ws-next" aria-label="向右查看更多页面" onClick={() => move(1)}><RightOutlined /></button>}
  </nav>;
}

const shortcuts = [
  ['/dashboard','今日',DashboardOutlined], ['/global','市场',CompassOutlined],
  ['/favorites','自选',StarOutlined], ['/research-desk','跟踪',ExperimentOutlined],
] as const;
function MobileDock({ onOpen }: { onOpen: () => void }) {
  const section = taskFor(useLocation().pathname);
  return <nav aria-label="常用导航" className="ws-dock">
    {shortcuts.map(([path,label,Icon]) =>
      <Link key={path} to={path} aria-current={(path === '/global' ? section?.group.short === '市场' : section?.task.paths[0] === path) ? 'location' : undefined}>
        <Icon />{label}
      </Link>)}
    <button type="button" onClick={onOpen} aria-haspopup="dialog"><MenuOutlined />更多</button>
  </nav>;
}

export function SidebarContent({ collapsed, onItemClick }: { collapsed: boolean; onItemClick?: () => void }) {
  const navigate = useNavigate();
  const location = useLocation();
  const admin = useAuthStore(s => s.user?.role === 'admin');
  const current = taskFor(location.pathname);
  const query = new URLSearchParams(location.search);
  const destination = (path: string) => path === location.pathname
    ? location : relatedPath(path, location.pathname, query);
  return <>
    <Link className="app-layout__logo" aria-label="AlloyResearch 首页" to="/dashboard" onClick={onItemClick}>
      <AlloyMark />
      {!collapsed && <span className="app-layout__logo-text">AlloyResearch</span>}
    </Link>
    <nav className="ws-nav" aria-label="主导航">
      {workspaceGroups.map(group => {
        const inGroup = group === current?.group;
        if (!admin && group.label === '运维') return null;
        // Present one destination per task. SectionLinks owns individual pages.
        const entries = group.tasks.flatMap(task => {
          const path = task.paths.find(candidate => canOpen(candidate, admin));
          return path ? [{ path, task }] : [];
        });
        if (!entries.length) return null;
        const Icon = iconMap[group.icon];
        const selected = entries.find(entry => entry.task === current?.task);
        // A one-task utility group should not open a one-item menu.
        if (group.auxiliary && entries.length === 1) {
          const {path, task} = entries[0];
          if (collapsed) return <div key={group.label} className={inGroup ? 'has-active' : ''}>
            <button type="button" className="workspace-rail" aria-label={task.label}
              title={task.label} aria-current={selected ? 'location' : undefined}
              onClick={() => { navigate(destination(path)); onItemClick?.(); }}>
              <Icon /><span>{group.short}</span>
            </button>
          </div>;
          return <Link key={group.label} className="ws-utility" to={destination(path)}
            onClick={onItemClick} aria-current={selected ? 'location' : undefined}>
            <Icon />{task.label}
          </Link>;
        }
        if (collapsed) return <div key={group.label} className={inGroup ? 'has-active' : ''}>
          <Dropdown trigger={['click']} placement="bottomLeft" menu={{
            items: entries.map(({path, task}) => ({key:path, label:path === '/agent-forum' ? <strong className="roundtable-item">{task.label}</strong> : task.label})),
            selectedKeys: selected ? [selected.path] : [],
            onClick: ({key}) => { navigate(destination(key)); onItemClick?.(); },
          }}>
            <button type="button" className="workspace-rail" aria-label={group.label} aria-haspopup="menu">
              <Icon /><span>{group.short}</span>
            </button>
          </Dropdown>
        </div>;
        const links = entries.map(({path, task}) => {
          const EntryIcon = iconMap[routesByPath.get(path)?.menu?.icon || ''] ?? Icon;
          return <Link key={path} to={destination(path)} onClick={onItemClick}
            className={path === '/agent-forum' ? 'roundtable-item' : undefined}
            aria-current={current?.task === task ? 'location' : undefined}>
            {!group.auxiliary && <EntryIcon />}{task.label}
          </Link>;
        });
        if (group.auxiliary) return <details className="ws-extra" key={group.label} open={inGroup}>
          <summary><Icon />{group.label}<DownOutlined /></summary>
          {links}
        </details>;
        return <div className="ws-group" key={group.label}>
          <span>{group.label}</span>
          {links}
        </div>;
      })}
    </nav>
  </>;
}

/* ------------------------------------------------------------
 * ThemeToggle — P3 (2026-07-16): 3-option segmented control for
 * Light / Dark / Follow-system.  Lives in the header right cluster
 * (desktop) and the Settings dropdown (mobile).
 *
 * Picking `'system'` tracks OS-level `prefers-color-scheme` and
 * keeps ConfigProvider in sync via the `themechange` event
 * dispatched by useTheme.
 * ------------------------------------------------------------ */
interface ThemeToggleProps {
  theme: Theme;
  effectiveTheme: 'light' | 'dark';
  systemPreference: 'light' | 'dark';
  onChange: (t: Theme) => void;
}

function ThemeToggle({ theme, effectiveTheme, systemPreference, onChange }: ThemeToggleProps) {
  // Tooltip on the whole control: tells the user what each option means
  // and notes the live OS preference when on 'system' (useful for QA).
  const tooltip =
    theme === 'system'
      ? `跟随系统（系统当前：${systemPreference === 'dark' ? '深色' : '浅色'} · 实际渲染：${effectiveTheme === 'dark' ? '深色' : '浅色'}）`
      : theme === 'dark'
      ? '当前：深色'
      : '当前：浅色';

  return (
    <Tooltip title={tooltip}>
      <Segmented
        className="app-layout__header-segmented"
        size="small"
        value={theme}
        onChange={(v) => onChange(v as Theme)}
        aria-label="切换主题模式"
        options={[
          {
            label: (
              <span className="app-layout__theme-toggle-option">
                <SunOutlined aria-hidden="true" /> <span>浅色</span>
              </span>
            ),
            value: 'light',
          },
          {
            label: (
              <span className="app-layout__theme-toggle-option">
                <MoonOutlined aria-hidden="true" /> <span>深色</span>
              </span>
            ),
            value: 'dark',
          },
          {
            label: (
              <span className="app-layout__theme-toggle-option">
                <DesktopOutlined aria-hidden="true" /> <span>跟随系统</span>
              </span>
            ),
            value: 'system',
          },
        ]}
      />
    </Tooltip>
  );
}

/* ------------------------------------------------------------
 * CollapseToggle — header control (desktop only) to fold the
 * sidebar to icon-only mode.  Moved here from the sidebar's
 * bottom per Phase 3 spec.
 * ------------------------------------------------------------ */
interface CollapseToggleProps {
  collapsed: boolean;
  onChange: (next: boolean) => void;
}

function CollapseToggle({ collapsed, onChange }: CollapseToggleProps) {
  return (
    <Tooltip title={collapsed ? '展开侧边栏' : '折叠侧边栏'}>
      <button
        type="button"
        className="app-layout__header-collapse"
        aria-label={collapsed ? '展开侧边栏' : '折叠侧边栏'}
        aria-pressed={collapsed}
        onClick={() => onChange(!collapsed)}
      >
        <span className="app-layout__header-collapse-icon" aria-hidden="true">
          {collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
        </span>
      </button>
    </Tooltip>
  );
}

/* ------------------------------------------------------------
 * ColorConventionToggle — header control for China (red-up /
 * green-down) vs US (green-up / red-down).  Phase 1 already
 * wires `<html data-color-convention>` for CSS variable
 * overrides; AppLayout writes the value to the DOM here.
 * ------------------------------------------------------------ */
function ColorConventionToggle() {
  const { colorConvention, setColorConvention } = useSettingsStore();
  return (
    <Segmented
      className="app-layout__header-segmented"
      size="small"
      value={colorConvention}
      onChange={(v) => setColorConvention(v as 'china' | 'us')}
      aria-label="切换涨跌色约定"
      options={[
        { label: '红涨绿跌', value: 'china' },
        { label: '绿涨红跌', value: 'us' },
      ]}
    />
  );
}

/* ------------------------------------------------------------
 * DensityToggle — header control for data density (P1-3).
 * Compact 32px / Comfortable 42px / Spacious 56px
 * ------------------------------------------------------------ */
function DensityToggle() {
  const { density, setDensity } = useSettingsStore();
  return (
    <Segmented
      className="app-layout__header-segmented"
      size="small"
      value={density}
      onChange={(v) => setDensity(v as 'compact' | 'comfortable' | 'spacious')}
      aria-label="切换信息密度"
      options={[
        { label: '紧凑', value: 'compact' },
        { label: '标准', value: 'comfortable' },
        { label: '宽松', value: 'spacious' },
      ]}
    />
  );
}

/* ============================================================
 * AppLayout — the app shell.
 * ============================================================ */
export default function AppLayout() {
  const { user, logout } = useAuthStore();
  const [profileOpen, setProfileOpen] = useState(false);
  const displayName = user?.nickname || user?.username || '用户';
  const {
    colorConvention,
    mode,
    setMode,
    learningMode,
    setLearningMode,
    density,
    crtEffect,
    setCrtEffect,
  } = useSettingsStore();
  const keyboardMenu = useRef(false);
  const { theme, setTheme, effectiveTheme, systemPreference } = useTheme();
  const [collapsed, setCollapsed] = useState(() => {
    try { return localStorage.getItem('alloy:nav') === 'rail' || (!localStorage.getItem('alloy:nav') && window.innerWidth < 1100); }
    catch { return true; }
  });
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [headerScrolled, setHeaderScrolled] = useState(false);
  const isMobile = useIsMobile();
  const navigate = useNavigate();
  const location = useLocation();
  useWorkspaceActivity(location.pathname);
  // Open the shared sheet without covering the current page’s controls.
  const openAISheet = useAIChatSheetStore((s) => s.openSheet);

  // WCAG 2.4.3: when the mobile nav drawer closes (either via the scrim
  // tap, the Esc key, or by selecting a nav item), return focus to the
  // hamburger trigger button in the header.
  useFocusRestore(isMobile && drawerOpen);

  // Command palette: ⌘K (mac) / Ctrl+K (win/linux) toggles it open, and
  // preserve the window event for programmatic search requests.
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && (e.key === 'k' || e.key === 'K')) {
        e.preventDefault();
        setPaletteOpen((prev) => !prev);
      }
    };
    const onOpenEvent = () => setPaletteOpen(true);
    window.addEventListener('keydown', onKeyDown);
    window.addEventListener('ad-research:open-command-palette', onOpenEvent);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('ad-research:open-command-palette', onOpenEvent);
    };
  }, []);

  // Header material: stay fully opaque at the top of the page, switch to
  // the frosted --material-regular surface once the user scrolls so
  // content passing underneath stays readable (2026-07-21).
  useEffect(() => {
    const onScroll = () => setHeaderScrolled(window.scrollY > 0);
    onScroll();
    window.addEventListener('scroll', onScroll, { passive: true });
    return () => window.removeEventListener('scroll', onScroll);
  }, []);

  // First-login auto-trigger: pop the onboarding tour once per user, and
  // only on the home page — on any other page it would cover the content
  // the user actually came for. Users can still reopen it manually from
  // the avatar menu ("重新触发新手引导") on any page.
  useEffect(() => {
    const userId = user?.id;
    if (!userId) return;
    if (location.pathname !== '/' && location.pathname !== '/dashboard') return;
    try {
      const key = `ad:onboarding:${userId}:shown`;
      if (localStorage.getItem(key) === '1') return;
      localStorage.setItem(key, '1');
      window.dispatchEvent(new CustomEvent('ad-research:reopen-onboarding'));
    } catch {
      /* localStorage may be unavailable */
    }
  }, [user?.id, location.pathname]);

  // Phase 1: 同步 colorConvention 到 <html data-color-convention>
  useEffect(() => {
    if (typeof document === 'undefined') return;
    document.documentElement.setAttribute('data-color-convention', colorConvention);
    // Invalidate cached chart colors (rise/fall convention changed).
    dispatchThemeChange();
  }, [colorConvention]);

  // Phase 7b (2026-07-11): 同步 density 到 <html data-density>
  useEffect(() => {
    if (typeof document === 'undefined') return;
    document.documentElement.setAttribute('data-density', density);
    dispatchThemeChange();
  }, [density]);

  // Phase 7b (2026-07-11): 同步 crtEffect 到 <html data-crt>
  useEffect(() => {
    if (typeof document === 'undefined') return;
    document.documentElement.setAttribute('data-crt', crtEffect ? 'on' : 'off');
    dispatchThemeChange();
  }, [crtEffect]);

  // One-shot "已开启学习模式" hint so users notice the new default without
  // having to dig into the avatar menu.
  useEffect(() => {
    const userId = user?.id;
    if (!userId) return;
    if (!learningMode) return;
    try {
      const key = `ad:learning-mode:intro-shown:${userId}`;
      if (localStorage.getItem(key) === '1') return;
      localStorage.setItem(key, '1');
      message.info('已开启学习模式 — 关键术语旁会显示解释', 4);
    } catch {
      /* localStorage may be unavailable */
    }
  }, [user?.id, learningMode]);

  // ── Breadcrumb: match menu routes, then fall back to a static map
  //     for dynamic path segments (e.g. /instruments/510300 → 标的详情).
  const breadcrumb = useMemo(() => {
    const path = location.pathname;
    if (path === '/' || path === '/dashboard') return null;

    const current = taskFor(path);
    if (!current) return null;
    const base = current.path;
    const holdings = path.match(/^\/etfs\/([^/]+)\/holdings-history\/?$/);
    const tail = holdings ? '' : path.slice(base.length + 1);
    const items: { label: string; path?: string }[] = [{ label: '今日', path: '/dashboard' }];
    const task = current.task;
    if (task.label !== labelFor(base) && task.paths.length > 1) {
      items.push({ label: task.label, path: task.paths[0] });
    }
    items.push({ label: tail ? DYNAMIC_SEGMENTS[base.slice(1)] || labelFor(base) : labelFor(base), path: base });
    if (holdings) {
      items.push({ label: holdings[1], path: '/instruments/' + holdings[1] }, { label: '持仓历史' });
    } else if (tail) items.push({ label: tail });
    return items;
  }, [location.pathname]);

  useEffect(() => {
    const title = breadcrumb?.slice(1).reverse().map(item => item.label).join(' · ')
      || (location.pathname === '/dashboard' ? '今日工作台' : '投研平台');
    document.title = title + ' · AlloyResearch';
  }, [breadcrumb, location.pathname]);

  // The AI chat page manages its own full-height layout (sticky input bar);
  // the global footer would shove the composer below the fold.
  const hideFooter = location.pathname === '/chat';

  return (
    <div className={isMobile && !hideFooter ? "app-layout ws-with-dock" : "app-layout"}>
      {/* a11y: keyboard/screen-reader users can skip the nav straight to
          the main content. Visually hidden until :focus-visible (styles
          in components-cleanup.css, token-based). */}
      <a href="#main-content" className="skip-to-content">
        跳到主内容
      </a>
      {/* Mobile Drawer (left edge, same nav as desktop sidebar) */}
      {isMobile && (
        <Drawer
          placement="left"
          aria-label="主导航"
          open={drawerOpen}
          onClose={() => setDrawerOpen(false)}
          width={288}
          closable={false}
          /* Lets polish.css exempt this drawer from the global
             "fill the viewport" mobile rule so the mask stays tappable. */
          rootClassName="app-nav-drawer"
        >
          <div className="app-layout__mobile-drawer">
            <SidebarContent collapsed={false} onItemClick={() => setDrawerOpen(false)} />
          </div>
        </Drawer>
      )}

      {/* Desktop Sidebar (fixed, collapsible) */}
      {!isMobile && (
        <aside
          className={`app-layout__sidebar ${collapsed ? 'app-layout__sidebar--collapsed' : ''}`}
        >
          <SidebarContent collapsed={collapsed} />
        </aside>
      )}

      {/* Main Content — id is the skip-to-content anchor target;
          tabIndex=-1 lets it receive programmatic focus on jump. */}
      <main
        id="main-content"
        tabIndex={-1}
        className={`app-layout__main ${isMobile ? 'app-layout__main--mobile' : ''}`}
      >
        {/* Header — sticky, 60px, opaque at rest / frosted material when scrolled */}
        <header
          className={`app-layout__header ${headerScrolled ? 'app-layout__header--scrolled' : ''}`}
        >
          <div className="app-layout__header-left">
            {isMobile && (
              <div
                role="button"
                tabIndex={0}
                aria-label="打开导航菜单"
                onClick={() => setDrawerOpen(true)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    setDrawerOpen(true);
                  }
                }}
                className="app-layout__icon-btn"
              >
                <MenuOutlined className="app-layout__menu-icon" aria-hidden="true" />
              </div>
            )}
            {!isMobile && <CollapseToggle collapsed={collapsed} onChange={value => {
              setCollapsed(value);
              try { localStorage.setItem('alloy:nav', value ? 'rail' : 'expanded'); }
              catch { /* Preferences can be unavailable in private browsing. */ }
            }} />}
            {(!breadcrumb || isMobile) && (
              <span className="workspace-brand" aria-hidden={!isMobile && !collapsed}>AlloyResearch</span>
            )}
            {!isMobile && breadcrumb && breadcrumb.length > 0 && (
              <nav aria-label="页面路径" className="app-layout__breadcrumb">
                {breadcrumb.map((item, idx) => {
                  const isLast = idx === breadcrumb.length - 1;
                  return (
                    <React.Fragment key={`${idx}-${item.label}`}>
                      {idx === 0 ? (
                        <HomeOutlined aria-hidden="true" className="app-layout__breadcrumb-home" />
                      ) : null}
                      {item.path && !isLast ? (
                        <span
                          role="link"
                          tabIndex={0}
                          onClick={() => navigate(item.path!)}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter' || e.key === ' ') {
                              e.preventDefault();
                              navigate(item.path!);
                            }
                          }}
                          className="app-layout__breadcrumb-link"
                        >
                          {item.label}
                        </span>
                      ) : (
                        <span
                          className="app-layout__breadcrumb-current"
                          aria-current={isLast ? 'page' : undefined}
                        >
                          {item.label}
                        </span>
                      )}
                      {!isLast && (
                        <RightOutlined
                          aria-hidden="true"
                          className="app-layout__breadcrumb-chevron"
                        />
                      )}
                    </React.Fragment>
                  );
                })}
              </nav>
            )}
          </div>

          <div className="app-layout__header-controls">
            {user && <ReleaseUpdates key={user.id} accountId={user.id} />}
            {isMobile && location.pathname !== '/chat' && (
              <button type="button" className="app-layout__icon-btn" aria-label="打开 AI 助手对话"
                aria-haspopup="dialog" onClick={openAISheet}>
                <RobotOutlined aria-hidden="true" />
              </button>
            )}
            <button
              type="button"
              className="app-layout__header-search"
              aria-label="全局搜索（⌘K / Ctrl+K）"
              aria-keyshortcuts={isMac ? 'Meta+K' : 'Control+K'}
              onClick={() => setPaletteOpen(true)}
            >
              <SearchOutlined aria-hidden="true" />
              {!isMobile && <>
                {location.pathname !== '/dashboard' && <span>搜索页面、标的、资讯</span>}
                <kbd className="app-layout__header-search-kbd" aria-hidden="true">
                  {isMac ? '⌘K' : 'Ctrl+K'}
                </kbd>
              </>}
            </button>
            <Dropdown
              trigger={['click']}
              placement="bottomRight"
              onOpenChange={open=>{
                if(open && keyboardMenu.current) requestAnimationFrame(()=>{
                  document.querySelector<HTMLElement>('.account-preferences .ant-dropdown-menu')?.focus();
                });
              }}
              overlayClassName="account-preferences"
              menu={{
                onKeyDownCapture: event => {
                  // Ant Menu focuses the containing item. Its nested radios do not get arrows.
                  if (!(event.target instanceof HTMLElement) ||
                      !event.target.matches('.account-theme-choice')) return;
                  if (!['ArrowLeft','ArrowRight','Enter',' '].includes(event.key)) return;
                  event.preventDefault();
                  event.stopPropagation();
                  const modes: Theme[] = ['light','dark','system'];
                  const offset = event.key === 'ArrowLeft' ? modes.length - 1 : 1;
                  setTheme(modes[(modes.indexOf(theme) + offset) % modes.length]);
                },
                items: [
                  {
                    key: 'mode',
                    label: (
                      <div
                        role="presentation"
                        onClick={(e) => e.stopPropagation()}
                        className="app-layout__user-menu-mode"
                      >
                        <div className="app-layout__user-menu-label">教学模式</div>
                        <Segmented
                          value={mode}
                          onChange={(v) => setMode(v as 'novice' | 'pro')}
                          size="small"
                          options={[
                            { label: '新手', value: 'novice' },
                            { label: '专业', value: 'pro' },
                          ]}
                        />
                      </div>
                    ),
                  },
                  {
                    key: 'learning-mode',
                    label: (
                      <div
                        role="presentation"
                        onClick={(e) => e.stopPropagation()}
                        className="app-layout__user-menu-mode"
                      >
                        <div className="app-layout__user-menu-label">
                          <BulbOutlined /> 学习模式
                        </div>
                        <div className="app-layout__user-menu-mode-hint">
                          <Switch
                            size="small"
                            checked={learningMode}
                            onChange={(v) => setLearningMode(v)}
                          />
                          <span className="app-layout__user-menu-mode-note">
                            开启后每个数字旁解释含义
                          </span>
                        </div>
                      </div>
                    ),
                  },
                  {
                    key: 'crt-effect',
                    label: (
                      <div
                        role="presentation"
                        onClick={(e) => e.stopPropagation()}
                        className="app-layout__user-menu-mode"
                      >
                        <div className="app-layout__user-menu-label">
                          <MonitorOutlined /> CRT 扫描线
                        </div>
                        <div className="app-layout__user-menu-mode-hint">
                          <Switch
                            size="small"
                            checked={crtEffect}
                            onChange={(v) => setCrtEffect(v)}
                          />
                          <span className="app-layout__user-menu-mode-note">
                            暗色模式下启用复古终端效果
                          </span>
                        </div>
                      </div>
                    ),
                  },
                  {
                    key: 'display-prefs',
                    type: 'group',
                    label: '显示偏好',
                    children: [
                      {
                        key: 'pref-theme',
                        className: 'account-theme-choice',
                        label: (
                          <div role="presentation" onClick={e=>e.stopPropagation()} className="app-layout__user-menu-mode">
                            <div className="app-layout__user-menu-label">外观主题</div>
                            <span className="ad-sr-only" aria-live="polite">
                              当前{{light:'浅色',dark:'深色',system:'跟随系统'}[theme]}，左右方向键切换
                            </span>
                            <ThemeToggle theme={theme} effectiveTheme={effectiveTheme}
                              systemPreference={systemPreference} onChange={setTheme} />
                          </div>
                        ),
                      },
                      {
                        key: 'pref-density',
                        label: (
                          <div
                            role="presentation"
                            onClick={(e) => e.stopPropagation()}
                            className="app-layout__user-menu-mode"
                          >
                            <div className="app-layout__user-menu-label">信息密度</div>
                            <DensityToggle />
                          </div>
                        ),
                      },
                      {
                        key: 'pref-color-convention',
                        label: (
                          <div
                            role="presentation"
                            onClick={(e) => e.stopPropagation()}
                            className="app-layout__user-menu-mode"
                          >
                            <div className="app-layout__user-menu-label">涨跌色约定</div>
                            <ColorConventionToggle />
                          </div>
                        ),
                      },
                    ],
                  },
                  {
                    key: 'profile',
                    icon: <SmileOutlined />,
                    label: '个人资料',
                    onClick: () => setProfileOpen(true),
                  },
                  {
                    key: 'notifications',
                    icon: <NotificationOutlined />,
                    label: '推送配置',
                    onClick: () => navigate('/notifications'),
                  },
                  {
                    key: 'notification-logs',
                    icon: <FileTextOutlined />,
                    label: '通知日志',
                    onClick: () => navigate('/notification-logs'),
                  },
                  {
                    key: 'reopen-onboarding',
                    icon: <BookOutlined />,
                    label: '重新触发新手引导',
                    onClick: () => {
                      window.dispatchEvent(
                        new CustomEvent('ad-research:reopen-onboarding')
                      );
                    },
                  },
                  { type: 'divider' },
                  {
                    key: 'logout',
                    icon: <LogoutOutlined />,
                    label: '退出登录',
                    onClick: () => {
                      navigate('/login', { replace: true, state: null });
                      void logout();
                    },
                  },
                ],
              }}
            >
              <button type="button" className="app-layout__user" aria-label={`${displayName}菜单`}
                aria-haspopup="menu"
                onPointerDown={()=>{ keyboardMenu.current=false; }}
                onKeyDown={e=>{ keyboardMenu.current=['Enter',' '].includes(e.key); }}>
                <span className="app-layout__avatar" aria-hidden="true">
                  {Array.from(displayName)[0].toUpperCase()}
                </span>
                {!isMobile && (
                  <span className="app-layout__username">{displayName}</span>
                )}
              </button>
            </Dropdown>
          </div>
        </header>

        {/* Page Content — padding per Phase 3 spec (32px desktop, 16px mobile) */}
        <div className="app-layout__content">
          <div className="app-layout__content-wrap" data-canvas={workspaceProfile(location.pathname)}>
            <SectionLinks admin={user?.role === 'admin'} />
            <Outlet />
            {!hideFooter && (
              <div className="app-layout__end">
                <footer className="app-layout__footer">
                  数据来源：Tushare / FRED / 新浪财经 · 更新时点以各数据源为准 · 本平台所有内容仅供参考，不构成投资建议 · © 2026 AlloyResearch
                </footer>
              </div>
            )}
          </div>
        </div>
      </main>
      {isMobile && !hideFooter && <MobileDock onOpen={() => setDrawerOpen(true)} />}

      {/* K14: global onboarding tour, mounts only when not completed. */}
      {profileOpen && <AccountProfile onClose={() => setProfileOpen(false)} />}
      <OnboardingTour />

      {isMobile && <AIChatSheet />}

      {/* ⌘K command palette + global search (2026-07-16). */}
      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />


      {/* P7c (2026-07-16): dev-only Web Vitals indicator. Tree-shaken
          out of production bundles by the `import.meta.env.DEV` gate. */}
      {import.meta.env.DEV && <PerformanceIndicator />}
    </div>
  );
}