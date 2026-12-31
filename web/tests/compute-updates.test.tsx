import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import client from '@/api/client';
import type { ResearchCase } from '@/api/researchDesk';
import AITransmission from '@/components/AITransmission';
import { ComputeRecordLink, ComputeUpdates } from '@/components/AITransmission/Updates';
import { aiDraft, sources } from '@/components/AITransmission/evidence';

vi.mock('@/api/client', () => ({default:{get:vi.fn(), request:vi.fn()}}));
const first = '2026-11-07';
const latest = '2026-12-05';
const permit = {
  symbol:'WEC.US',kind:'exhibit',date:'2026-12-04',version:'0000783325-26-000117',
  title:'申请材料齐备',basis:'WEC 第 13 页',detail:'许可决定未知。',url:sources.december.url,
};
const secondary = {
  symbol:'TER.US',kind:'secondary',date:'2026-12-31',version:'9676718 · ba86834f0549',
  title:'积压量仍待核实',basis:'站内报道',detail:'11 月底发言，不能推断新单。',url:'/news/9676718',
};
function saved(symbol='WEC.US', day=first) {
  const params = new URLSearchParams({question:'ai-transmission',symbol,aiAsOf:day});
  const draft = aiDraft(symbol,params)!;
  return {id:19,symbol,thesis:'私人判断 '+draft.thesis,created_on:'2026-12-31',reviews:[]} as unknown as ResearchCase;
}
function view(node: React.ReactNode) {
  return <QueryClientProvider client={new QueryClient()}>
    <MemoryRouter initialEntries={['/intelligence?view=ai-chain&aiAsOf='+first]} future={{v7_startTransition:true,v7_relativeSplatPath:true}}>
      {node}
    </MemoryRouter></QueryClientProvider>;
}
beforeEach(()=>{
  vi.mocked(client.get).mockImplementation(async (url,config)=>{
    if(url!=='/ai-chain/transmission') throw Error('unexpected request');
    const baseline=config?.params.baseline;
    return {data:{baseline,as_of:'2026-12-31T14:55:54+08:00',items:baseline===first?[permit,secondary]:[secondary]}};
  });
});
afterEach(()=>{cleanup();vi.resetAllMocks();});

it('keeps the earlier edition frozen and explicitly closes the follow-up on cutoff changes',async()=>{
  render(view(<AITransmission/>));
  expect(client.get).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('查看基准日之后的资料'));
  expect(await screen.findByText(secondary.title)).toBeVisible();
  expect(screen.getByText(permit.title)).toBeVisible();
  expect(screen.queryByText('带入本次核对')).toBeNull();
  fireEvent.click(screen.getByText('截至 12 月 5 日'));
  expect(screen.queryByText(secondary.title)).toBeNull();
  expect(screen.getByText('查看基准日之后的资料')).toHaveAttribute('aria-expanded','false');
  expect(client.request).not.toHaveBeenCalled();
});

it('sends no private case details and requires an explicit personal review',async()=>{
  const onReview=vi.fn();
  const item=saved();
  const root=render(view(<ComputeUpdates item={item} onReview={onReview}/>));
  expect(await screen.findByText(permit.title)).toBeVisible();
  expect(screen.getByText(/不能作事后验证/)).toBeVisible();
  expect(screen.queryByText(secondary.title)).toBeNull();
  expect(client.get).toHaveBeenCalledWith('/ai-chain/transmission',{params:{baseline:first},signal:expect.any(AbortSignal)});
  expect(onReview).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('带入本次核对'));
  const attachment=onReview.mock.calls[0][0];
  expect(attachment).toContain('算力核对 · WEC.US · 0000783325-26-000117');
  expect(attachment).not.toContain('私人判断');
  const text='个人判断\n\n'+attachment;
  root.rerender(view(<ComputeRecordLink symbol={item.symbol} text={text}/>));
  expect(await screen.findByText(/查所附版本/)).toHaveAttribute('href',permit.url);
  root.rerender(view(<ComputeRecordLink symbol="TER.US" text={text}/>));
  expect(screen.queryByText(/查所附版本/)).toBeNull();
  for(const changed of [text.replace(permit.url,'https://evil.invalid/'),text.replace(permit.version,'other'),text.replace(permit.title,'已批准'),text.replace('2026-12-31 14:55','2026-11-08 14:55')]) {
    root.rerender(view(<ComputeRecordLink symbol={item.symbol} text={changed}/>));
    await screen.findByText(/未能重现/);
    expect(screen.queryByText(/查所附版本/)).toBeNull();
    expect(document.querySelector('a[href*=evil]')).toBeNull();
  }
  root.rerender(view(<ComputeUpdates item={{...item,reviews:[{evidence:text} as ResearchCase['reviews'][number]]}} onReview={onReview}/>));
  expect(await screen.findByText('核对记录已附此版本')).toBeVisible();
  expect(screen.queryByText('带入本次核对')).toBeNull();
  expect(client.request).not.toHaveBeenCalled();
});

it('shows genuine unknowns separately from read failures and ignores unrelated or archived notes',async()=>{
  const onReview=vi.fn();
  const item=saved('WEC.US',latest);
  const root=render(view(<ComputeUpdates item={{...item,archived:true}} onReview={onReview}/>));
  root.rerender(view(<ComputeUpdates item={{...item,symbol:'TER.US'}} onReview={onReview}/>));
  expect(client.get).not.toHaveBeenCalled();
  vi.mocked(client.get).mockRejectedValueOnce(Error('offline'));
  root.rerender(view(<ComputeUpdates item={item} onReview={onReview}/>));
  fireEvent.click(await screen.findByText('重新读取'));
  expect(await screen.findByText(/本次范围内没有新增/)).toBeVisible();
  expect(screen.queryByText('带入本次核对')).toBeNull();
  root.rerender(view(<ComputeUpdates item={saved('TER.US',latest)} onReview={onReview}/>));
  expect(await screen.findByText(secondary.title)).toBeVisible();
  expect(screen.getByText(/站内报道/)).toHaveAttribute('href',secondary.url);
  await waitFor(()=>expect(onReview).not.toHaveBeenCalled());
});
