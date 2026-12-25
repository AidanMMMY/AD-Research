import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { BacktestReview, commonEndpoint, correlationPairs, PairSummary } from '@/components/workflow/Analysis';
import { safeSymbol, ResearchLinks, CandidateBar, DraftIdeas } from '@/components/workflow/ResearchTools';
import { useAuthStore } from '@/stores/auth';

afterEach(cleanup);

it('aligns the comparison endpoint to a shared observation, keeping true zero', () => {
  const series = [{ name:'A', values:[null,0,1] }, { name:'B', values:[0,2,null] }];
  expect(commonEndpoint(['d1','d2','d3'], series)).toBe(1);
  expect(commonEndpoint(['d1'], series)).toBe(-1);
  expect(commonEndpoint(['d1'], [])).toBe(-1);
});

it('excludes unavailable pairs while preserving zero, counts and deep links', () => {
  const codes = ['A', 'B', 'C'];
  const matrix = [[1,null,0],[null,1,-0.75],[0,-0.75,1]];
  expect(correlationPairs(codes, matrix).map(r=>r.value)).toEqual([-0.75,0]);
  render(<MemoryRouter><PairSummary codes={codes} matrix={matrix}
    observations={[[8,1,5],[1,7,6],[5,6,7]]} /></MemoryRouter>);
  expect(screen.getByText('0.000')).toBeInTheDocument();
  expect(screen.getByText('5')).toBeInTheDocument();
  expect(screen.getAllByRole('link')[0]).toHaveAttribute('href', '/comparison?codes=B%2CC');
});

it('limits review to three and distinguishes incomparable results', () => {
  const rows = [1,2,3,4].map(id=>({id, strategy_id:id, etf_code:id===3?'B':'A',
    start_date:'2025-01-01', end_date:'2025-03-31', metrics:{total_return:0}, trade_count:0}));
  render(<MemoryRouter><BacktestReview rows={rows} /></MemoryRouter>);
  fireEvent.click(screen.getByText(/并排复核/));
  const boxes=screen.getAllByRole('checkbox');
  fireEvent.click(boxes[0]);
  fireEvent.click(boxes[1]);
  expect(screen.getByRole('status')).toHaveTextContent('同标的');
  fireEvent.click(boxes[2]);
  expect(screen.getByRole('status')).toHaveTextContent('不宜直接排名');
  expect(boxes[3]).toBeDisabled();
  expect(screen.getAllByText('0.00%')).toHaveLength(3);
  fireEvent.click(boxes[2]);
  expect(boxes[3]).toBeEnabled();
});

it('passes only an explicit symbol and does not start an AI request on navigation', () => {
  expect(safeSymbol('a,b')).toBe('');
  expect(safeSymbol('a?x=user')).toBe('');
  const draft = vi.fn();
  render(<MemoryRouter><ResearchLinks symbol=" 600519.sh " omit="定期报告" />
    <DraftIdeas symbol="600519.SH" select={draft}/></MemoryRouter>);
  expect(screen.queryByText('定期报告')).toBeNull();
  expect(screen.getByText('跟踪判断')).toHaveAttribute('href','/research-desk?symbol=600519.SH');
  expect(draft).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('反向验证'));
  expect(draft).toHaveBeenCalledWith(expect.stringContaining('600519.SH'));
});

it('retains picks across results but isolates a new session', async () => {
  const ui=(code:string)=><MemoryRouter><CandidateBar rows={[{code}]} /></MemoryRouter>;
  const {rerender}=render(ui('ABC'));
  fireEvent.mouseDown(screen.getByRole('combobox'));
  fireEvent.click((await screen.findAllByText('ABC')).at(-1)!);
  rerender(ui('DEF'));
  expect(screen.getByText('收益对比')).toHaveAttribute('href','/comparison?codes=ABC');
  act(()=>useAuthStore.setState(s=>({session:s.session+1})));
  expect(screen.queryByText('收益对比')).toBeNull();
});
