import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import SECFilings from '@/pages/SECFilings';
import { ResearchLinks } from '@/components/workflow/ResearchTools';

const get = vi.hoisted(() => vi.fn());
const post = vi.hoisted(() => vi.fn());
vi.mock('@/api/client', () => ({default: {get, post}}));
vi.mock('@/hooks/useBreakpoint', async importOriginal => ({
  ...await importOriginal<typeof import('@/hooks/useBreakpoint')>(), useIsMobile: () => true,
}));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.clearAllMocks(); });

function Location() {
  return <output data-testid="location">{useLocation().search}</output>;
}

it('passes US symbols to SEC research but does not route Hong Kong tickers there', () => {
  render(<MemoryRouter><ResearchLinks symbol="AAPL.US"/><ResearchLinks symbol="0700.HK"/></MemoryRouter>);
  expect(screen.getByRole('link', {name:'查 SEC'})).toHaveAttribute('href','/sec-filings?symbol=AAPL.US');
});

it('uses matching totals before pagination and keeps the filing link and filter context', async () => {
  vi.stubGlobal("matchMedia", () => ({matches:false, addListener:vi.fn(), removeListener:vi.fn(), addEventListener:vi.fn(), removeEventListener:vi.fn()}));
  const url = 'https://www.sec.gov/Archives/edgar/data/320193/0000320193-24-000123-index.html';
  get.mockImplementation(async (path:string) => {
    if (path.endsWith('/coverage')) return {data:{total_filings:240}};
    const success = path.includes('extraction_status=success');
    return {data:{
      items: success ? [] : [{id:1, ticker:'AAPL', filing_url:url, filing_date:'2024-11-01',
        report_period:'2024-09-28', form_type:'10-K', extraction_status:'pending'}],
      total: success ? 0 : 46, status_counts:{all:46, pending:46, success:0, failed:0},
    }};
  });
  render(<MemoryRouter initialEntries={['/sec-filings?symbol=AAPL.US&status=pending&page=2']}>
    <QueryClientProvider client={new QueryClient()}><SECFilings/><Location/></QueryClientProvider>
  </MemoryRouter>);
  const link = await screen.findByRole('link', {name:/SEC 原件/});
  expect(link).toHaveAttribute('href', url);
  expect(link).toHaveClass('hairline-row');
  expect(screen.queryByRole('link', {name:'标的详情'})).toBeNull();
  expect(screen.queryByRole('link', {name:'行情'})).toBeNull();
  expect(screen.getByRole('button', {name:/待提取/})).toHaveTextContent('46');
  expect(screen.queryByText('分批刷新')).toBeNull();
  expect(screen.queryByText('同步当前代码')).toBeNull();
  fireEvent.click(screen.getByRole('button', {name:/已提取/}));
  await waitFor(() => expect(get).toHaveBeenCalledWith(expect.stringMatching(/page=1&.*ticker=AAPL.US.*extraction_status=success/)));
  expect(await screen.findByText('暂无 SEC 公告')).toBeVisible();
  expect(screen.getByTestId('location')).toHaveTextContent('?symbol=AAPL.US&status=success');
  expect(post).not.toHaveBeenCalled();
});

it('opens one filing on demand, keeps unlike periods separate and does not inherit figures across versions', async () => {
  vi.stubGlobal('matchMedia', () => ({matches:false, addListener:vi.fn(), removeListener:vi.fn(), addEventListener:vi.fn(), removeEventListener:vi.fn()}));
  const original = {
    id: 16, ticker: 'AAPL', instrument_code: 'AAPL.US', cik: '0000320193', form_type: '10-K', filing_date: '2024-11-01',
    report_period: '2024-09-28', extraction_status: 'success', accession_number: '0000320193-24-000123',
  };
  const other = {...original, id: 17, form_type: '10-K/A', accession_number: '0000320193-24-000124', extraction_status: 'pending'};
  const sales = {namespace: 'us-gaap', concept: 'Revenues', unit: 'USD'};
  get.mockImplementation(async (path:string) => {
    if (path.endsWith('/coverage')) return {data:{}};
    if (path.endsWith('/16')) return {data:{...original, related_filings: [other],
      evidence: [{...sales, period_start:'2023-10-01', value:'9007199254740993'},
        {...sales, period_start:'2024-07-01', value:'0'}],
      excluded_observations: 2, conflicting_contexts: 1,
    }};
    if (path.endsWith('/17')) return {data:{...other, related_filings:[original], evidence: [],
      extracted_metrics:[{value: 999999}]}};
    return {data:{items:[original], total:42, status_counts:{all:42, success:42}}};
  });
  render(<MemoryRouter initialEntries={['/sec-filings?symbol=AAPL.US&page=2']}>
    <QueryClientProvider client={new QueryClient()}><SECFilings/><Location/></QueryClientProvider>
  </MemoryRouter>);
  const open = await screen.findByRole('button', {name:/查看证据/});
  expect(screen.getByRole('link', {name:'标的详情'})).toHaveAttribute('href','/instruments/AAPL.US');
  expect(screen.getByRole('link', {name:'行情'})).toHaveAttribute('href','/instruments/AAPL.US');
  expect(get).not.toHaveBeenCalledWith('/sec-filings/16');
  fireEvent.click(open);
  expect(await screen.findByText('9,007,199,254,740,993')).toBeVisible();
  expect(screen.getByText('2024-07-01 至 2024-09-28')).toBeVisible();
  expect(screen.getByText('2023-10-01 至 2024-09-28')).toBeVisible();
  expect(screen.getByText(/1 组数值冲突/)).toBeVisible();
  expect(screen.getByTestId('location')).toHaveTextContent('symbol=AAPL.US&page=2&filing=16');
  fireEvent.click(screen.getByRole('button',{name:/修订版/}));
  expect(await screen.findByText(/本份申报的 XBRL 数值待提取/)).toBeVisible();
  expect(screen.queryByText(/9,007,199|999999/)).toBeNull();
  expect(screen.getByTestId('location')).toHaveTextContent('filing=16&version=17');
  fireEvent.click(screen.getByRole('button', {name:/收起证据/}));
  expect(screen.getByTestId('location').textContent).toBe('?symbol=AAPL.US&page=2');
  expect(post).not.toHaveBeenCalled();
});
