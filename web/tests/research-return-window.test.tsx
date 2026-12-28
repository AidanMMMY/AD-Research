import { MemoryRouter } from 'react-router-dom';
import { cleanup, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';
import ReturnComparison from '@/pages/ReturnComparison';

vi.mock('@/hooks/useAIHelp', () => ({ useAIHelp: () => ({ open: vi.fn() }) }));
vi.mock('@/components/InstrumentSelector', () => ({ default: () => null }));
vi.mock('@/components/ReturnCurve', () => ({ default: () => <div>报价曲线</div> }));
vi.mock('@/hooks/useBreakpoint', () => ({ useIsMobile: () => false }));
vi.mock('@/api/market', () => ({
  marketApi: {
    snapshot: async () => ({ data: { items: [] } }),
    history: async (code: string) => ({
      data: { items: (code === 'AAA' ? [21, 22] : [22, 23]).map(day => ({
        trade_date: '2026-12-' + day, close: 100 + day,
      })) },
    }),
  },
}));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it('keeps the chart but does not present a zero-period comparison as flat returns', async () => {
  vi.stubGlobal('matchMedia', () => ({
    matches: false, addEventListener() {}, removeEventListener() {},
  }));
  render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter initialEntries={['/comparison?codes=AAA,BBB']} future={{v7_startTransition:true,v7_relativeSplatPath:true}}>
      <ReturnComparison />
    </MemoryRouter>
  </QueryClientProvider>);
  await screen.findByText(/缺少可比期末/);
  expect(screen.queryByText(/共同截止/)).toBeNull();
  expect(screen.getByText('报价曲线')).toBeInTheDocument();
});
