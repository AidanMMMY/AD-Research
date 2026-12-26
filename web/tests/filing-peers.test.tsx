import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';
import PeerComparison from '@/pages/CninfoReports/PeerComparison';

const get=vi.hoisted(()=>vi.fn());
vi.mock('@/api/client',()=>({default:{get}}));
afterEach(()=>{cleanup();get.mockReset();});
function view() {
  const open=vi.fn();
  render(<MemoryRouter><QueryClientProvider client={new QueryClient()}><PeerComparison openReport={open}/></QueryClientProvider></MemoryRouter>);
  return open;
}
it('loads only when requested and exposes both inputs for a computed percentage',async()=>{
  const cell={header:22,page:23,table:'合并利润表',label:'其中：营业收入',current:'200000000',prior:'100000000',growth:'100.00'};
  get.mockResolvedValue({data:{as_of:'2026-12-26T21:29:00+08:00',companies:[
    {name:'甲',symbol:'600000.SH',report_id:31,margin:'-50.00',cells:{sales:cell,operating:{...cell,table:'合并现金流量表',current:'-100000000',page:30}}},
    {name:'乙',symbol:'600001.SH',issue:'版本待核对'},
  ]}});
  const open=view();
  expect(get).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('同业对照'));
  expect(await screen.findByText(/乙 · 版本待核对/)).toBeVisible();
  fireEvent.click(screen.getByRole('button',{name:/甲 经营现金流 \/ 营收/}));
  expect(screen.getByText(/合并利润表 · 表头第 22 页/)).toBeVisible();
  expect(screen.getByText(/合并现金流量表 .*第 30 页/)).toBeVisible();
  fireEvent.click(screen.getByText('查看站内报告'));
  expect(open).toHaveBeenCalledWith(31);
  expect(get).toHaveBeenCalledTimes(1);
});
it('keeps failures distinct from missing samples',async()=>{
  get.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({data:{companies:[]}});
  view();
  fireEvent.click(screen.getByText('同业对照'));
  fireEvent.click(await screen.findByText('重试'));
  expect(await screen.findByText('暂无可核对样本')).toBeVisible();
});
