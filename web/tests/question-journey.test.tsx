import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import client from '@/api/client';
import ResearchDesk from '@/pages/ResearchDesk';
import FilingChanges from '@/pages/FilingChanges';
import { draftExcerpt, comparisonLink, readExcerpt } from '@/pages/FilingChanges/draft';
import { cashReference, questionSource } from '@/pages/CninfoReports/liquorEvidence';
import SourceCheck from '@/pages/News/SourceCheck';
import type { NewsArticle } from '@/types/news';

vi.mock('@/api/client', () => ({default:{get:vi.fn(),request:vi.fn()}}));
beforeEach(() => {
  const style=window.getComputedStyle.bind(window);
  vi.stubGlobal('getComputedStyle',(e:Element)=>style(e));
});
afterEach(()=>{cleanup();vi.resetAllMocks();vi.unstubAllGlobals();});

const symbol='603589.SH';
const article = {id:9481817,source:'huxiu',title:'开瓶率',published_at:'2026-12-23T11:58:17+00:00'};
const sample='对照开瓶活动，水井坊、口子窖均被提及。';
function story(fields={}, original=sample) {
  render(<MemoryRouter future={{v7_startTransition:true,v7_relativeSplatPath:true}}><SourceCheck item={{...article,...fields} as NewsArticle} original={original}
    label="原文" initial onChange={()=>{}}/></MemoryRouter>);
}

it('supports checking a named issuer in the curated article without inferring cash collection',()=>{
  story();
  fireEvent.click(screen.getByRole('button',{name:'口子窖'}));
  expect(screen.getByText(sample)).toBeVisible();
  expect(screen.getByText(/未提今世缘/)).toBeVisible();
  expect(screen.getByRole('link',{name:/回到三家/})).toHaveAttribute('href','/cninfo-reports?peers=liquor-2025#cash-question');
  expect(client.get).not.toHaveBeenCalled();
});
it.each([[{duplicate_of:42},sample],[{published_at:'2025-12-23T00:00:00Z'},sample],[{source:'other'},sample],
  [{id:10},sample],[{},'仅有口子窖开瓶率。'],[{link_only:true},sample]])(
  'does not present matching headlines, copies, or unsupported article versions as a link %o',(fields,text)=>{
    story(fields,text);
    expect(screen.queryByRole('link',{name:/回到三家/})).toBeNull();
  });

const filing = (id:number, year:number) => ({id, fiscal_year:year, published:(year+1)+'-04-30',
  title:'隔离年报'+id, announcement_id:'990'+id, source_url:null, has_text:true, limited:true,
  extraction_status:'extracted',text_length:130});
const previous=filing(1,2024), current=filing(2,2025);
const change={before:null,after:'隔离样例，不代表真实年报。',kind:'after'};
const excerpt=draftExcerpt(symbol,'annual',previous,current,change)!;
const thesis='我的初始假设\n'+questionSource(symbol);

it('recovers only the retained issuer-specific reference and exact filing pair',()=>{
  expect(cashReference(symbol,thesis)?.pages).toEqual([80,81]);
  expect(cashReference('600779.SH',thesis)).toBeUndefined();
  expect(cashReference(symbol,thesis.replace('1225145285','000'))).toBeUndefined();
  expect(comparisonLink(symbol,excerpt)).toBe('/filing-changes?symbol=603589.SH&type=annual&previous=1&current=2');
  expect(comparisonLink('600779.SH',excerpt)).toBeUndefined();
  expect(readExcerpt(symbol,'15',{filing:{caseId:'3',text:excerpt}})).toBeUndefined();
  expect(draftExcerpt(symbol,'annual',current,previous,change)).toBeUndefined();
});

const item={id:3,version:4,created_on:'2026-12-30',symbol,thesis,contrary:'实际反例',due_on:'2027-01-01',
  reviews:[],shared:[],filing:{title:'年报',date:current.published,kind:'annual',id:current.id}};
function mount(path:string,cases:unknown[]=[item]) {
  vi.mocked(client.get).mockImplementation(async url=>{
    if(url==='/research-desk') return {data:{cases,today:'2026-12-30',incoming:[]}};
    if(url==='/cninfo-reports/changes') return {data:{previous,current,status:'compared',
      versions:[previous,current,filing(4,2025)],changes:[change],total:1}};
    throw new Error('unexpected request');
  });
  vi.mocked(client.request).mockResolvedValue({data:{ok:true}});
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter initialEntries={[path]}
    future={{v7_startTransition:true,v7_relativeSplatPath:true}}>
    <Routes><Route path="/research-desk" element={<ResearchDesk/>} />
      <Route path="/filing-changes" element={<FilingChanges/>}/></Routes>
  </MemoryRouter></QueryClientProvider>);
}
it('round trips a versioned case and explicitly appends selected excerpts without a model call',async()=>{
  mount('/research-desk?case=3');
  expect(await screen.findByText(/还没有追加核对/)).toBeVisible();
  expect(screen.getByText(/未晚于判断记录日/)).toBeVisible();
  expect(screen.getByText('原件第 81 页 ↗')).toHaveAttribute('href',
    'https://static.cninfo.com.cn/finalpage/2026-04-23/1225145285.PDF#page=81');
  fireEvent.click(screen.getByText('核对两期原文'));
  expect(await screen.findByText(/修订关系未知/)).toBeVisible();
  expect(screen.getByText(/财年有 2 条目录/)).toBeVisible();
  const link=screen.getByText(/带回原判断核对/);
  expect(link).toHaveAttribute('href','/research-desk?case=3&case_code=603589.SH');
  fireEvent.click(link);
  const review=await screen.findByLabelText('依据与新判断');
  await waitFor(()=>expect(screen.getByText(/缺原件链接 · 可能截断 · 未匹配/)).toBeVisible());
  expect(client.request).not.toHaveBeenCalled();
  fireEvent.change(review,{target:{value:'    '}});
  fireEvent.submit(document.querySelector('.rd-form')!);
  expect(client.request).not.toHaveBeenCalled();
  fireEvent.change(review,{target:{value:'仅有单侧摘录，无法确认。'}});
  fireEvent.submit(document.querySelector('.rd-form')!);
  await waitFor(()=>expect(client.request).toHaveBeenCalledWith({
    method:'post',url:'/research-desk/cases/3/reviews',data:expect.objectContaining({
      version:4,verdict:'uncertain',report_id:null,evidence:'仅有单侧摘录，无法确认。\n\n'+excerpt}),
  }));
  expect(client.request).toHaveBeenCalledTimes(1);
});
it('does not add evidence to another case of the same ticker when access is missing',async()=>{
  mount('/filing-changes?symbol=603589.SH&from_case=4');
  fireEvent.click(await screen.findByText(/带回原判断核对/));
  await screen.findByText(/无权查看/);
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(client.request).not.toHaveBeenCalled();
});
it('requires the user to write their own judgement before creating a case with an excerpt',async()=>{
  mount('/filing-changes?symbol=603589.SH');
  fireEvent.click(await screen.findByText(/起草私人判断/));
  expect(await screen.findByLabelText('我的判断')).toHaveValue('');
  expect(screen.getByLabelText('标的代码')).toHaveAttribute('readonly');
  fireEvent.change(screen.getByLabelText('我的判断'),{target:{value:'   '}});
  fireEvent.change(screen.getByLabelText('什么会改变我的判断'),{target:{value:'待核对'}});
  fireEvent.submit(document.querySelector('.rd-form')!);
  expect(client.request).not.toHaveBeenCalled();
});
it('keeps real review text and dates distinct from the pending report and original thesis',async()=>{
  mount('/research-desk?case=3',[{...item,changed:true,reviews:[{day:'2027-01-02',verdict:'revise',
    original_due:'2027-01-01',report_title:null,evidence:'用户写下的反例\n\n'+excerpt}]}]);
  expect(await screen.findByText('最近核对 · 2027-01-02 · 修正判断')).toBeVisible();
  expect(screen.getByRole('heading',{name:/我的初始假设/})).toBeVisible();
  expect(screen.getByText(/库内最新定期报告 · 待查/)).toBeVisible();
  expect(screen.getByRole('link',{name:/回查所记两期版本/})).toHaveAttribute('href',comparisonLink(symbol,excerpt));
  expect(client.request).not.toHaveBeenCalled();
});
