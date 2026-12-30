import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes, useSearchParams } from 'react-router-dom';
import client from '@/api/client';
import AITransmission from '@/components/AITransmission';
import { aiDraft, aiReference, dates, sources, trialPath } from '@/components/AITransmission/evidence';
import ResearchDesk from '@/pages/ResearchDesk';

vi.mock('@/api/client', () => ({default:{get:vi.fn(),request:vi.fn()}}));
beforeEach(() => {
  const style=window.getComputedStyle.bind(window);
  vi.stubGlobal('getComputedStyle',(e:Element)=>style(e));
});
afterEach(()=>{cleanup();vi.resetAllMocks();vi.unstubAllGlobals();});

function Desk() {
  const [params] = useSearchParams();
  return <div data-case={params.get('case_code')}><ResearchDesk/></div>;
}

function mount(path='/intelligence?view=ai-chain') {
  let cases:unknown[]=[];
  vi.mocked(client.get).mockImplementation(async url => {
    if (url!=='/research-desk') throw Error('unexpected request');
    return {data:{cases,today:'2026-12-30',incoming:[]}};
  });
  vi.mocked(client.request).mockImplementation(async config => {
    cases=[{...config.data, id:7,version:1,created_on:'2026-12-30',reviews:[],shared:[]}];
    return {data:{id:7}};
  });
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter initialEntries={[path]}
    future={{v7_startTransition:true,v7_relativeSplatPath:true}}>
    <Routes><Route path="/research-desk" element={<Desk/>} />
      <Route path="/intelligence" element={<AITransmission/>}/></Routes>
  </MemoryRouter></QueryClientProvider>);
}

it('replays reviewed external exhibits without future evidence or background requests',()=>{
  mount('/intelligence?view=ai-chain&aiAsOf=2026-11-07');
  expect(screen.getByText('3.2 GW')).toBeVisible();
  expect(screen.getByText('10.72 亿美元')).toBeVisible();
  expect(screen.queryByText(/申请材料齐备/)).toBeNull();
  expect(screen.queryByText(/12 月 4 日/)).toBeNull();
  expect(screen.getByText(/WEC · 11/)).toHaveAttribute('href',sources.november.url);
  fireEvent.click(screen.getByText('截至 12 月 5 日'));
  expect(screen.getByRole('status')).toHaveTextContent('预测未变');
  expect(screen.getByRole('status')).toHaveTextContent('未见新增并网实绩');
  expect(screen.getByText(/申请材料齐备/)).toHaveTextContent('Port Washington');
  expect(screen.getByText(/12 月 4 日/)).toHaveAttribute('href',sources.december.url);
  fireEvent.click(screen.getByText(/哪些证据会改变判断/));
  expect(screen.getByText(/同一项预测/)).toBeVisible();
  expect(screen.getByText(/第三方容量交付/)).toHaveTextContent('394 亿美元');
  expect(document.querySelectorAll('a[target="_blank"]')).toHaveLength(5);
  expect(client.get).not.toHaveBeenCalled();
  expect(client.request).not.toHaveBeenCalled();
});

it('preserves the selected context on cancel and writes nothing',async()=>{
  mount('/intelligence?view=ai-chain&stage=power&aiAsOf=2026-11-07');
  fireEvent.click(screen.getByText(/起草 WEC/));
  expect(await screen.findByLabelText('标的代码')).toHaveAttribute('readonly');
  expect(screen.getByLabelText('标的代码')).toHaveValue('WEC.US');
  expect((screen.getByLabelText('我的判断') as HTMLTextAreaElement).value).not.toContain('12/04');
  expect(screen.getByText(/另开产业链/)).toHaveAttribute('href',
    '/intelligence?view=ai-chain&stage=power&aiAsOf=2026-11-07#ai-transmission');
  fireEvent.click(screen.getByRole('button',{name:/取\s*消/}));
  expect(await screen.findByText(/起草 WEC/)).toBeVisible();
  expect(screen.queryByText(/申请材料齐备/)).toBeNull();
  expect(client.request).not.toHaveBeenCalled();
});

it.each([['WEC.US','12/04',sources.december.url],['TER.US','10/30',sources.ter.url]])(
  'keeps a private editable hypothesis and restores its exact sources after explicit save %s',async(symbol,stamp,url)=>{
    mount();
    fireEvent.click(screen.getByText(symbol==='WEC.US'? /起草 WEC/ : /起草 Teradyne/));
    const thesis = await screen.findByLabelText('我的判断') as HTMLTextAreaElement;
    expect(thesis.value).toContain(stamp);
    const edited = '个人假设 · '+thesis.value;
    fireEvent.change(thesis,{target:{value:edited}});
    expect(client.request).not.toHaveBeenCalled();
    fireEvent.submit(document.querySelector('.rd-form')!);
    await waitFor(()=>expect(client.request).toHaveBeenCalledWith({
      method:'post',url:'/research-desk/cases',data:expect.objectContaining({symbol,thesis:edited}),
    }));
    const back=await screen.findByText(/回看当期产业链/);
    expect(back).toHaveAttribute('href',trialPath(dates[1]));
    expect(document.querySelector('.rd-record-links a[href="'+url+'"]')).not.toBeNull();
    expect(screen.getByRole('heading',{name:/个人假设/})).not.toHaveTextContent('外部原件');
    await waitFor(()=>expect(document.querySelector('[data-case]')).toHaveAttribute('data-case',symbol));
    fireEvent.click(screen.getByText('核对证据'));
    expect(await screen.findByRole('radio',{name:'证据不足'})).toBeChecked();
    expect(client.request).toHaveBeenCalledTimes(1);
  });

it('rejects unrelated symbols, mixed modes, unrecognized dates, changed citations and unsafe destinations',()=>{
  const params = new URLSearchParams('symbol=TER.US&question=ai-transmission&aiAsOf=2026-11-07');
  const draft = aiDraft('TER.US',params)!;
  expect(aiReference('TER.US',draft.thesis)?.originals).toEqual([sources.ter]);
  expect(aiReference('WEC.US',draft.thesis)).toBeUndefined();
  expect(aiReference('TER.US',draft.thesis.replace('441091','999999'))).toBeUndefined();
  expect(aiDraft('MSFT.US',params)).toBeUndefined();
  for(const extra of ['report=33','track=1','aiAsOf=2026-12-05','case=7']) {
    expect(aiDraft('TER.US',new URLSearchParams(params+'&'+extra))).toBeUndefined();
  }
  expect(trialPath(dates[0],'//other.example.invalid')).toBe(trialPath(dates[0]));
  mount('/intelligence?view=ai-chain&aiAsOf=2026-11-01');
  expect(screen.getByRole('status')).toHaveTextContent('没有核验样本');
  expect(screen.queryByText(/起草 WEC/)).toBeNull();
});
