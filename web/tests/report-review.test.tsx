import type { DigestReport, Review } from "@/api/digest";
import Coverage from "@/pages/Digest/Coverage";
import {cleanup, fireEvent, render, screen} from '@testing-library/react';
import {afterEach, expect, it} from 'vitest';
import {parsePeriod, RadarVerdict, ReviewTrail} from '@/pages/Digest/OpportunityRadar';

afterEach(cleanup);
it('keeps legacy editions unbadged and pending or contested work visible',()=>{
  const {rerender}=render(<ReviewTrail/>);
  expect(screen.queryByRole('group')).toBeNull();
  rerender(<ReviewTrail review={{status:'held',total:1,checks:[{key:'T1',status:'conflict',quote:'证据',finding:'原单位',reason:'币种不一致'}]}}/>);
  expect(screen.getByText(/存在争议/)).toBeVisible();
  expect(screen.getByText(/币种不一致/)).toBeInTheDocument();
  rerender(<ReviewTrail review={{status:'pending'}}/>);
  expect(screen.getByText(/复核未完成/)).toBeVisible();
  expect(parsePeriod('year')).toBe('week');
  expect(parsePeriod('quarter')).toBe('quarter');
});

it('shows safe failure stage and does not reflect arbitrary diagnostic text', () => {
  const view = render(<ReviewTrail review={{ status: 'pending', stage: 'evidence', reason: 'quote' }} />);
  expect(view.getByText(/提取证据阶段 · 引文未能与原始材料逐字对应/)).toBeInTheDocument();
  view.rerender(<ReviewTrail review={{ status: 'pending', stage: 'review', reason: 'untrusted-debug-text' }} />);
  expect(view.queryByText(/untrusted-debug-text/)).toBeNull();
  expect(view.getByText(/复核稿件阶段 · 尚未取得完整复核结果/)).toBeInTheDocument();
});

it('distinguishes provider length truncation from quota and from a conflicting claim', () => {
  render(<ReviewTrail review={{ status: 'pending', stage: 'evidence', reason: 'output_truncated', total: 7 }} />);
  expect(screen.getByText(/提取证据阶段 · 模型输出达到长度上限，未采纳截断结果/)).toBeInTheDocument();
  expect(screen.queryByText(/两轮复核通过/)).toBeNull();
});


const disagreement = { key:'T2', status:'conflict', quote:'原题称交付', finding:'引用的是出口', reason:'统计口径不同' };

it('places the exact model concern next to its topic and keeps the citation reachable', () => {
  const review = {status:'held' as const, checks:[disagreement]};
  const view = render(<RadarVerdict item="T2" review={review}/>);
  expect(screen.getByText(/T2 · 复核有分歧/)).toBeVisible();
  expect(screen.getByText(/统计口径不同/)).toBeVisible();
  fireEvent.click(screen.getByText('查看核对依据'));
  expect(screen.getByText('原题称交付')).toBeVisible();
  view.rerender(<RadarVerdict item="P2" review={review}/>);
  expect(screen.queryByText(/统计口径不同/)).toBeNull();
  expect(screen.getByText(/P2 · 暂无完整核对记录/)).toBeVisible();
});

it('does not present a disputed legacy overview as a correction by the editor', () => {
  const review = {status:'held' as const, checks:[{...disagreement, key:'OVERVIEW'}]};
  const view = render(<RadarVerdict item="OVERVIEW" review={review}/>);
  expect(screen.getByText(/旧版未单列主线材料/)).toBeVisible();
  expect(screen.getByText(/统计口径不同/)).not.toBeVisible();
  view.rerender(<RadarVerdict item="OVERVIEW" scope={['甲/印度/渠道']} review={review}/>);
  expect(screen.getByText(/统计口径不同/)).toBeVisible();
  expect(screen.getByText(/甲\/印度\/渠道/)).toBeInTheDocument();
});

it('distinguishes completed checks in a partial report from missing and duplicate results', () => {
  const pass = {...disagreement, status:'pass', reason:'题目和材料一致'};
  const review = {status:'pending' as const, checks:[pass]};
  const view = render(<RadarVerdict item="T2" review={review}/>);
  expect(screen.getByText('T2 · 材料核对通过')).toBeVisible();
  for (const checks of [[pass,pass], [{...pass, quote:''}], [{...pass,status:'other'}], []]) {
    view.rerender(<RadarVerdict item="T2" review={{...review,checks}}/>);
    expect(screen.getByText(/暂无完整核对记录/)).toBeVisible();
    expect(screen.queryByText(/材料核对通过/)).toBeNull();
  }
  view.rerender(<RadarVerdict item="T2"/>);
  expect(view.container).toBeEmptyDOMElement();
  view.rerender(<RadarVerdict item="T2" review={{status:'off'}}/>);
  expect(view.container).toBeEmptyDOMElement();
});

it('does not certify an incomplete edition in the review index', () => {
  const pass = {...disagreement, status:'pass'};
  render(<ReviewTrail index={{T2:'制造', OVERVIEW:'主线'}} review={{status:'passed', total:2, checks:[pass]}}/>);
  expect(screen.getByText(/核对记录不完整/)).toBeVisible();
  expect(screen.queryByText(/两轮复核通过/)).toBeNull();
  fireEvent.click(screen.getByText(/核对记录不完整/));
  expect(screen.getByRole('button',{name:/主线.*待核/})).toBeVisible();
});

it('offers a blind, local review with a single selected draft, no reviewer advice or contacts',()=>{
  const review = {status:'held' as const,checks:[{key:'T1',status:'conflict',quote:'出口记录',reason:'不该带走',finding:'也不应带走'}]};
  const material = {cutoff:'2026-12-27',draft:'交付增长 test@example.org',sources:['公开报道']};
  const view = render(<RadarVerdict review={review} item="T1" material={material}/>);
  const text = (view.container.querySelector('textarea') as HTMLTextAreaElement).value;
  for(const value of ['交付增长','出口记录','公开报道',material.cutoff]) expect(text).toContain(value);
  expect(text).not.toMatch(/带走|example.org/);
  view.rerender(<RadarVerdict item="T1" review={{...review,status:'restricted'}} material={material}/>);
  expect(view.container.querySelector('textarea')).toBeNull();
  view.rerender(<RadarVerdict item="T1" review={{...review,checks:review.checks.concat(review.checks)}} material={material}/>);
  expect(view.container.querySelector('textarea')).toBeNull();
});

it('shows an independent objection and does not turn missing or held judgments into approval',()=>{
  const checks=[{key:'T1',status:'pass',quote:'原始销售数据',finding:'独立审核',reason:'原文核实'}];
  const extra={status:'held' as const,model:'kimi-k3.1-pro',checks:[{key:'T1',status:'conflict',quote:'累计出口',reason:'出口与交付不等价'}]};
  const review={status:'held' as const,checks,total:1,third:extra};
  const v=render(<RadarVerdict item="T1" review={review}/>);
  expect(screen.getByText(/第三审有分歧/)).toBeVisible();
  expect(screen.queryByText(/三轮通过/)).toBeNull();
  v.rerender(<ReviewTrail review={{...review,status:'pending',third:{status:'pending',reason:'budget'}}}/>);
  expect(screen.getByText(/剩余预算不足/)).toBeInTheDocument();
  v.rerender(<ReviewTrail review={{...review,status:'passed',third:{...extra,status:'passed',checks:[]}}}/>);
  expect(screen.getByText(/核对记录不完整/)).toBeInTheDocument();
});

it('shows completed items independently of accepted claims, coverage and delivery', () => {
  const review: Review = {
    status:'pending', stage:'review', failed_batch:2, completed:4, total:7,
    checks:['pass','conflict','unknown','pass'].map((status,i)=>({
      key:String(i),status,quote:'原文',finding:'发现',reason:'复核说明',
    })),
    recovery:{batch:2, stage:'review',cause:'invalid_json',status:'attempted'},
  };
  const report = {
    data_snapshot_json:{edition:'m3_daily',coverage_gaps:['sellside'],review},
    status:'partial',sections_json:Array.from({length:6},()=>({status:'success',chars:800})),
  } as DigestReport;
  render(<><Coverage report={report}/><ReviewTrail review={review}/></>);
  expect(screen.getByText(/已核对 4 \/ 7 项，其中 2 项通过/)).toBeVisible();
  fireEvent.click(screen.getByText(/已核对 4/));
  expect(screen.getByText(/第 2 批 · 复核稿件阶段/)).toBeVisible();
  expect(screen.getByText(/已补核一次/)).toBeVisible();
  expect(screen.getByText('6 节正文齐全')).toBeVisible();
  expect(screen.getByText(/数据覆盖不足 · 券商研报/)).toBeVisible();
  expect(screen.getByText('未满足邮件投递条件')).toBeVisible();
});

it('does not mistake an unavailable third review for a rejection of every item', () => {
  render(<ReviewTrail review={{status:'pending',total:7,dual_status:'passed',third:{status:'pending',reason:'budget'}}}/>);
  expect(screen.getByText(/两轮已通过 · 第三审待核/)).toBeVisible();
  expect(screen.queryByText(/0 \/ 7 项通过/)).toBeNull();
});

it('keeps an explicit same-market rank mismatch separate from a model pass', () => {
  render(<ReviewTrail review={{status:'held',total:1,rank_conflicts:[{code:'BRK.B.US',stated:5,expected:2}],
    checks:[{key:'watchlist_lens',status:'pass',quote:'原证据',reason:'模型通过',finding:'原结论'}]}}/>);
  expect(screen.getByText(/0 \/ 1 项通过/)).toBeInTheDocument();
  expect(screen.getByText(/BRK.B.US 稿件第 5 名，本期同市场榜单第 2 名/)).toBeInTheDocument();
  expect(screen.getByText(/模型通过/)).toBeInTheDocument();
});
