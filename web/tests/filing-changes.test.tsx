import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import FilingChanges from '@/pages/FilingChanges';
import client from '@/api/client';

vi.mock('@/api/client', () => ({ default: { get: vi.fn() } }));
afterEach(cleanup);

function show() {
  render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }} initialEntries={['/filing-changes?symbol=600519.SH&type=q1']}>
      <FilingChanges />
    </MemoryRouter>
  </QueryClientProvider>);
}

it('shows an explicit gap and keeps the symbol in the research link', async () => {
  vi.mocked(client.get).mockResolvedValue({ data: {
    status: 'insufficient', versions: [], previous: null, current: null, changes: [], total: 0,
  } });
  show();
  expect(await screen.findByText(/不足两期/)).toBeInTheDocument();
  expect(client.get).toHaveBeenCalledWith('/cninfo-reports/changes',
    expect.objectContaining({ params: expect.objectContaining({ ts_code: '600519.SH', adjunct_type: 'q1' }) }));
  expect(screen.getByRole('link', { name: /跟踪/ })).toHaveAttribute('href', '/research-desk?symbol=600519.SH');
});

it('links each excerpt to the selected pair and preserves the pair on topic changes', async () => {
  const versions = [3, 2, 1].map(id => ({
    id, fiscal_year: 2022 + id, published: '2026-04-01', title: '第' + id + '份',
    has_text: true, text_length: 100, extraction_status: 'extracted', announcement_id: String(id),
    source_url: 'https://static.cninfo.com.cn/finalpage/2026-04-01/' + id + '.PDF',
  }));
  vi.mocked(client.get).mockResolvedValue({ data: {
    status: 'compared', versions, previous: versions[1], current: versions[0], total: 1,
    changes: [{kind: 'numbers', before: '当前毛利率10%。', after: '当前毛利率12%。'}],
  } });
  show();
  expect(await screen.findByText('12%')).toBeInTheDocument();
  expect(screen.getAllByRole('link', {name: /原始 PDF/})).toHaveLength(2);
  fireEvent.change(screen.getByLabelText('基期版本'), {target: {value: '1'}});
  await waitFor(() => expect(client.get).toHaveBeenCalledWith('/cninfo-reports/changes',
    expect.objectContaining({params: expect.objectContaining({previous_id: '1', current_id: '3'})})));
  fireEvent.click(await screen.findByRole('button', {name: /风\s*险/}));
  await waitFor(() => expect(client.get).toHaveBeenCalledWith('/cninfo-reports/changes',
    expect.objectContaining({params: expect.objectContaining({previous_id: '1', current_id: '3', topic: 'risk'})})));
});
