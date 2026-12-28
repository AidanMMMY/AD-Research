import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import DiscoveryEditions from '@/pages/DiscoveryEditions';
import { taskFor, relatedPath } from '@/navigation';

const get=vi.hoisted(()=>vi.fn());
vi.mock('@/api/client',()=>({default:{get}}));
vi.mock('@/components/Sparkline',()=>({default:()=>null}));
const item = {code:'SAMPLE.US',name:'隔离样本',month:.043,quarter:.086,volatility:.22,percentile:.42,
  drawdown:-.07,without_best:.031,below_peak:-.03,window:[100,106,108.6]};
const issue={week:'2026-12-21',published_at:'2026-12-28T00:00:00Z',version:'price-path-v1',
  dates:['2026-09-28','2026-11-25','2026-12-24'],eligible:35,universe:42,excluded:{缺数据:7},
  stories:[{id:'steady',title:'本期问题',qualified:1,items:[item]}]};
const archive={weeks:[issue.week,'2026-12-14'],expected:issue.week,edition:issue};

function open(path:string) {
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter initialEntries={[path]}>
    <DiscoveryEditions/>
  </MemoryRouter></QueryClientProvider>);
}
afterEach(()=>{cleanup();get.mockReset();});

it('only carries the compatible market into a frozen issue',()=>{
  expect(taskFor('/discovery-editions')?.group.label).toBe('发现');
  expect(relatedPath('/discovery-editions','/scores',new URLSearchParams('market=us&template_id=3'))).toBe('/discovery-editions?market=US');
});

it('reads the requested issue, reveals the countercheck and keeps historical market scope',async()=>{
  get.mockResolvedValueOnce({data:archive})
    .mockResolvedValueOnce({data:{...archive,edition:{...issue,week:'2026-12-14',reason:'暂停排名'}}})
    .mockResolvedValueOnce({data:{weeks:[],edition:null}});
  open('/discovery-editions?market=US&week=2026-12-21');
  const name = await screen.findByText('隔离样本');
  fireEvent.click(name);
  expect(name.closest('details')).toHaveAttribute('open');
  expect(screen.getByText(/去掉最大单日/)).toHaveTextContent('3.10%');
  expect(screen.getByText(/查看当前行情/)).toHaveAttribute('href','/instruments/SAMPLE.US');
  expect(get).toHaveBeenCalledTimes(1);
  fireEvent.change(screen.getByLabelText('查看往期周刊'),{target:{value:'2026-12-14'}});
  await screen.findByText('暂停排名');
  expect(screen.queryByText('隔离样本')).toBeNull();
  fireEvent.click(screen.getByText('A 股'));
  await screen.findByText('该市场未收录所选期次。');
  expect(get).toHaveBeenLastCalledWith('/discovery-editions',{params:{market:'A股',week:'2026-12-14'}});
});

it('keeps failed reads distinct from unpublished issues',async()=>{
  get.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({data:{edition:null,weeks:[]}});
  open('/discovery-editions');
  fireEvent.click(await screen.findByText('重新读取'));
  await screen.findByText('该市场尚未刊发周刊。');
});
