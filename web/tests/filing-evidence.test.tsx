import { cleanup, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';
import type { CninfoReportDetail } from '@/types/cninfoReport';
import Evidence from '@/pages/CninfoReports/Evidence';

const search=vi.hoisted(() => vi.fn());
vi.mock('@/api/cninfoReportApi', () => ({ cninfoReportApi: {search} }));
afterEach(cleanup);

function view(pdf:string,hasText=true) {
  const report = {id:42,fiscal_year:2025,evidence:{pdf,has_text:hasText,text_chars:200000,
    possible_cut:hasText,title_year:2026,cold_verified:false,indexed:false}} as CninfoReportDetail;
  render(<QueryClientProvider client={new QueryClient()}><Evidence report={report}/></QueryClientProvider>);
}
it('keeps unverified text separate from originals and does not search on mount', () => {
  view('unlinked');
  expect(screen.getByText(/未关联 PDF/)).toBeVisible();
  expect(screen.getByText(/登记财年不一致/)).toHaveTextContent(/历史上限/);
  expect(screen.getByText(/未验证冷归档/)).toBeVisible();
  expect(search).not.toHaveBeenCalled();
});
it('flags conflicted originals and offers no search for an empty extraction', () => {
  view('checksum_conflict',false);
  expect(screen.getByText(/原件指纹与采集记录冲突/)).toBeVisible();
  expect(screen.queryByLabelText('检索本篇')).toBeNull();
});
