import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import { useChartPalette } from '@/hooks/useChartPalette';
import { metricText } from '@/pages/InstrumentDetail/MarketMetrics';
import { readFileSync } from 'node:fs';
const workspace = readFileSync('src/styles/global/workspace.css', 'utf8');
const reading = readFileSync('src/styles/global/reading.css', 'utf8');
const theme = readFileSync('src/styles/theme.css', 'utf8');

afterEach(() => {
  cleanup();
  document.documentElement.removeAttribute('style');
  document.dispatchEvent(new Event('themechange'));
});

it('re-reads canvas axes, legend, tooltip and series on a live theme switch', () => {
  const setColors = (value: string) => {
    for (const key of ['--accent','--text-secondary','--text-primary','--border-default','--bg-elevated']) {
      document.documentElement.style.setProperty(key, value);
    }
    document.dispatchEvent(new Event('themechange'));
  };
  setColors('#123456');
  const {result} = renderHook(useChartPalette);
  expect(result.current.series[0]).toBe('#123456');
  act(() => setColors('#abcdef'));
  expect(result.current.label).toBe('#abcdef');
  expect(result.current.splitLine.lineStyle.color).toBe('#abcdef');
  expect(result.current.tooltip.backgroundColor).toBe('#abcdef');
  expect(result.current.textStyle.color).toBe('#abcdef');
  expect(result.current.series[0]).toBe('#abcdef');
});

it('uses semantic navigation colors across the expanded sidebar, rail and mobile drawer', () => {
  expect(workspace).toMatch(/\.app-layout__sidebar, \.app-layout__mobile-drawer\s*\{[^}]*background: var\(--nav-surface\)/);
  expect(workspace).toMatch(/\.app-nav-drawer \.ant-drawer-body\s*\{[^}]*var\(--nav-surface\)/);
  for (const style of [workspace, reading]) expect(style).toContain('background: var(--nav-selected); color: var(--nav-selected-text)');
  expect(theme).toContain('--nav-surface: var(--card-bg)');
  expect(theme).toMatch(/:root\[data-theme="dark"\]\s*\{[^}]*--nav-surface: var\(--alloy-night\)/);
});

it('keeps real zero, sign, percent and ETF price precision distinct from missing metrics', () => {
  expect(metricText('return_1m', null, 3)).toBe('—');
  expect(metricText('return_1m', 0, 3)).toBe('0.00%');
  expect(metricText('return_3m', 0.0134, 3)).toBe('+1.34%');
  expect(metricText('max_drawdown_1y', -0.1011, 3)).toBe('-10.11%');
  expect(metricText('rsi14', 51.32, 3)).toBe('51.32');
  expect(metricText('ma5', 3.999, 3)).toBe('3.999');
});

it('does not overwrite another tab’s stored choice when the system theme changes', async()=>{
  const { useTheme } = await import('@/hooks/useTheme');
  const key = 'ad-research-theme';
  const before = window.matchMedia;
  let change: ((event:{matches:boolean})=>void) | undefined;
  window.matchMedia = (()=>({matches:false,
    addEventListener:(_:string,fn:typeof change)=>{change=fn;},removeEventListener:()=>{},
  })) as unknown as typeof window.matchMedia;
  try {
    localStorage.setItem(key,'system');
    const {result,unmount} = renderHook(useTheme);
    localStorage.setItem(key,'light');
    act(()=>change?.({matches:true}));
    expect(result.current.effectiveTheme).toBe('dark');
    expect(localStorage.getItem(key)).toBe('light');
    act(()=>result.current.setTheme('dark'));
    expect(localStorage.getItem(key)).toBe('dark');
    unmount();
  } finally {
    window.matchMedia=before;
    localStorage.removeItem(key);
  }
});
