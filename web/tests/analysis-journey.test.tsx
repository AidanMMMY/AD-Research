import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { PairSummary } from '@/components/workflow/Analysis';
import { CandidateBar } from '@/components/workflow/ResearchTools';
import { relatedPath } from '@/navigation';
import DiscoveryEditions from '@/pages/DiscoveryEditions';
import AnalysisOrigin from '@/pages/ReturnComparison/AnalysisOrigin';
import { useAuthStore } from '@/stores/auth';
import { sampleDates, scoreAlignment, validOrigin } from '@/utils/analysisJourney';

const get = vi.hoisted(()=>vi.fn());
vi.mock('@/api/client',()=>({default:{get}}));
vi.mock('@/components/Sparkline',()=>({default:()=>null}));

afterEach(()=>{ cleanup(); get.mockReset(); });

function renderPath(path:string) {
  render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter initialEntries={[path]} future={{v7_startTransition:true,v7_relativeSplatPath:true}}>
      <div className="app-layout__content">
        <Routes>
          <Route path="/discovery-editions" element={<DiscoveryEditions/>}/>
          <Route path="/screen" element={<CandidateBar rows={[{code:'XYZ'}]}
            returnParams={new URLSearchParams('market=US&score_min=75&page=3&limit=20')}/>}/>
          <Route path="/scores" element={<CandidateBar rows={[{code:'AAA'}]}/>}/>
          <Route path="/comparison" element={<AnalysisOrigin/>}/>
        </Routes>
      </div>
    </MemoryRouter>
  </QueryClientProvider>);
}

it('keeps true zero, missing scores and unknown dates separate from mixed trading days',()=>{
  expect(sampleDates([
    {composite_score:0,trade_date:'2026-12-24'},
    {composite_score:14,trade_date:'2026-12-22'},
    {composite_score:null,trade_date:null},
  ])).toEqual({label:'2026-12-22 至 2026-12-24（跨日）',unknown:1,missingScores:1});
  expect(scoreAlignment([
    {composite_score:0,trade_date:'2026-12-24',score_trade_date:'2026-12-24'},
    {composite_score:67,trade_date:'2026-12-24',score_trade_date:'2026-12-23'},
    {composite_score:50,trade_date:'2026-12-24'}, {composite_score:null},
  ])).toEqual({same:1,different:1,unknown:1});
  expect(sampleDates([{trade_date:'2026-12-24'},{}]).label).not.toContain('同日');
});

it('only carries instrument codes and a known source across analysis tabs',()=>{
  for (const invalid of ['https://x','//x','scores.foo/bar','edition.US.2026-12-01?x=1','edition.JP.2026-12-01']) {
    expect(validOrigin(invalid)).toBeUndefined();
    expect(relatedPath('/correlation','/comparison',new URLSearchParams({codes:'A,B',via:invalid})))
      .toBe('/correlation?codes=A%2CB');
  }
  expect(relatedPath('/holdings-overlap','/comparison',new URLSearchParams('codes=A,B&via=scores.foo&note=private')))
    .toBe('/holdings-overlap?codes=A%2CB&via=scores.foo');
});

it('returns to a sorted result and restores position without copying private parameters to comparison links',async()=>{
  renderPath('/scores?market=us&sort_by=score_trend&page=2');
  fireEvent.mouseDown(screen.getByRole('combobox'));
  fireEvent.click((await screen.findAllByText('AAA')).at(-1)!);
  const compare = screen.getByText('收益对比');
  expect(compare).toHaveAttribute('href','/comparison?codes=AAA&via=scores.default');
  const content = document.querySelector('.app-layout__content')!;
  content.scrollTop = 248;
  fireEvent.click(compare);
  content.scrollTop = 0;
  const back = screen.getByText(/返回评分排名/);
  expect(back).toHaveAttribute('href','/scores?market=us&sort_by=score_trend&page=2');
  fireEvent.click(back);
  await waitFor(()=>expect(content.scrollTop).toBe(248));
  expect(screen.getByRole('combobox')).toHaveFocus();
  fireEvent.click(screen.getByText('收益对比'));
  act(()=>useAuthStore.setState(s=>({session:s.session+1})));
  expect(screen.getByText(/返回评分排名/)).toHaveAttribute('href','/scores');
  expect(screen.getByText(/原页面条件未保留/)).toBeInTheDocument();
});

it('keeps effective saved screen filters in memory and restores the selected list',async()=>{
  renderPath('/screen');
  fireEvent.mouseDown(screen.getByRole('combobox'));
  fireEvent.click((await screen.findAllByText('XYZ')).at(-1)!);
  const link = screen.getByText('收益对比');
  expect(link).toHaveAttribute('href','/comparison?codes=XYZ&via=screen.default');
  fireEvent.click(link);
  const back = screen.getByText(/返回条件筛选/);
  expect(back).toHaveAttribute('href','/screen?market=US&score_min=75&page=3&limit=20');
  fireEvent.click(back);
  expect(screen.getByText('收益对比').getAttribute('href')).toContain('codes=XYZ');
});

it('checks actual archived picks before carrying a weekly sample to analysis and back',async()=>{
  const week = '2026-12-21';
  const item = {name:'示例',month:.04,quarter:.08,volatility:.22,percentile:.42,
    drawdown:-.07,without_best:.03,below_peak:-.03,window:[100,108]};
  const stories = ['steady','recovery'].map((id,i)=>({id,title:id,qualified:1,
    items:[{...item,code:i?'B.US':'A.US'}]}));
  get.mockResolvedValue({data:{weeks:[week],expected:week,edition:{
    week,stories,dates:['2026-12-21','2026-12-22'],eligible:35,universe:42,excluded:{缺数据:7},
    version:'test',published_at:'2026-12-28T00:00:00Z',
  }}});
  renderPath('/discovery-editions?market=US&week='+week);
  fireEvent.click(await screen.findByLabelText('对比 A.US'));
  fireEvent.click(screen.getByLabelText('对比 B.US'));
  expect(screen.getByText('相关性')).toHaveAttribute('href','/correlation?codes=A.US%2CB.US&via=edition.US.'+week);
  fireEvent.click(screen.getByText('收益对比'));
  expect(await screen.findByText(/当期复权收盘价/)).toHaveTextContent('可比 35/42 只 · 清单中 2/2');
  expect(screen.getByText(/不复现历史专题/)).toBeInTheDocument();
  fireEvent.click(screen.getByText(/返回美股专题/));
  expect(screen.getByLabelText('对比 A.US')).toBeChecked();
  expect(screen.getByLabelText('对比 B.US')).toBeChecked();
  expect(get).toHaveBeenCalledOnce();
});

it('does not attach coverage or picks to an unavailable issue',async()=>{
  get.mockResolvedValue({data:{weeks:[],edition:null}});
  renderPath('/comparison?codes=ABC.US&via=edition.US.2026-12-21');
  await screen.findByText(/未能核实该期样本/);
  expect(screen.getByText(/返回美股专题/)).toHaveAttribute('href','/discovery-editions?market=US&week=2026-12-21');
  expect(screen.queryByText(/当期复权收盘价/)).toBeNull();
});

it('shows matched bounds and the cause of excluded pairs, never replacing missing data with zero',()=>{
  render(<MemoryRouter initialEntries={['/correlation?via=scores.abc']}>
    <PairSummary codes={['A','B','C']} matrix={[[1,0,null],[0,1,null],[null,null,null]]}
      observations={[[7,5,2],[5,6,3],[2,3,4]]}
      interval_bounds={[[null,['2026-12-01','2026-12-10'],null]]}/>
  </MemoryRouter>);
  expect(screen.getByText('0.000')).toBeInTheDocument();
  expect(screen.getByText('2026-12-01 至 2026-12-10')).toBeInTheDocument();
  fireEvent.click(screen.getByText(/未能计算 2 对/));
  expect(screen.getByText(/A \/ C · 仅 2 段/)).toBeVisible();
  expect(screen.getByText('对比收益')).toHaveAttribute('href','/comparison?codes=A%2CB&via=scores.abc');
});
