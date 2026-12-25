import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import React from 'react';
import { cleanup, fireEvent, render, waitFor } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import InstrumentSentimentPanel from '@/pages/SentimentDashboard';
import { AIHelpProvider } from '@/components/AIHelpProvider';
import { researchApi } from '@/api/research';

vi.mock('@/api/research', () => ({
  researchApi: {
    getAIStatus: vi.fn(),
    getSentiment: vi.fn(),
    ingestSentiment: vi.fn(),
  },
}));

// jsdom 无 matchMedia，antd 组件（Slider/Tag 等）需要
if (!window.matchMedia) {
  window.matchMedia = ((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia;
}

const mocked = vi.mocked(researchApi);

const SENTIMENT = {
  instrument_code: 'AAPL.US',
  name: 'Apple',
  name_zh: null,
  avg_score: 0.5,
  label: 'positive',
  positive_count: 3,
  negative_count: 1,
  neutral_count: 2,
  total_articles: 6,
  period_days: 7,
};

let currentSearch = '';

function LocationProbe() {
  const {search} = useLocation();
  React.useEffect(() => { currentSearch = search; }, [search]);
  return null;
}

function renderPanel(initialEntry: string, initialCode?: string) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <AIHelpProvider>
          <InstrumentSentimentPanel initialCode={initialCode} />
        </AIHelpProvider>
        <LocationProbe />
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe('InstrumentSentimentPanel ?code= 回写', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    currentSearch = '';
    mocked.getAIStatus.mockResolvedValue({ data: { available: true } } as any);
    mocked.getSentiment.mockResolvedValue({ data: SENTIMENT } as any);
    mocked.ingestSentiment.mockResolvedValue({ data: {} } as any);
  });

  // vitest globals=false，RTL 不自动 cleanup，需手动卸载避免跨用例 DOM 累积
  afterEach(() => cleanup());

  it('查询输入的代码并保留原有 URL 参数，不发起采集', async () => {
    const {getByRole, getByPlaceholderText} = renderPanel('/sentiment?tab=instrument&window=14');
    fireEvent.change(getByPlaceholderText('标的代码 (如 AAPL.US)'), {target:{value:' aapl.us '}});
    fireEvent.click(getByRole('button', {name:'查询已有结果'}));
    await waitFor(() => expect(currentSearch).toContain('code=AAPL.US'));
    expect(currentSearch).toContain('window=14');
    expect(mocked.ingestSentiment).not.toHaveBeenCalled();
  });

  it('深链只读取已有样本，手动采集最多七天', async () => {
    const {getByRole} = renderPanel('/sentiment?tab=instrument&code=510300.SH&window=30','510300.SH');
    await waitFor(() => expect(mocked.getSentiment).toHaveBeenCalledWith('510300.SH', 30));
    expect(mocked.ingestSentiment).not.toHaveBeenCalled();
    fireEvent.click(getByRole('button', {name:/手动分析近 7 天/}));
    await waitFor(() => expect(mocked.ingestSentiment).toHaveBeenCalledWith('510300.SH', 7));
    expect(mocked.ingestSentiment).toHaveBeenCalledTimes(1);
  });

  it('更换标的后必须重新查询，避免误分析旧标的', async () => {
    const view = renderPanel('/sentiment?tab=instrument&code=510300.SH', '510300.SH');
    await waitFor(() => expect(mocked.getSentiment).toHaveBeenCalledWith('510300.SH',7));
    fireEvent.change(view.getByPlaceholderText('标的代码 (如 AAPL.US)'), {target:{value:'SPY.US'}});
    expect(view.getByRole('button', {name:/手动分析/})).toHaveProperty('disabled', true);
    fireEvent.click(view.getByRole('button', {name:'查询已有结果'}));
    await waitFor(() => expect(currentSearch).toContain('code=SPY.US'));
    expect(mocked.ingestSentiment).not.toHaveBeenCalled();
  });

  it('上游失败时保留观察窗口，不重复触发', async () => {
    mocked.ingestSentiment.mockRejectedValue({response:{data:{detail:{error_message:'来源不可用'}}}});
    const view = renderPanel('/sentiment?tab=instrument&code=AAPL.US', 'AAPL.US');
    fireEvent.click(view.getByRole('button', {name:/手动分析/}));
    await view.findByText('来源不可用');
    expect(mocked.ingestSentiment).toHaveBeenCalledTimes(1);
    expect(currentSearch).toBe('?tab=instrument&code=AAPL.US');
  });
});
