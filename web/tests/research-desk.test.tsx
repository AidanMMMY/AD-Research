import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import ResearchDesk from '@/pages/ResearchDesk';
import client from '@/api/client';

vi.mock('@/api/client', () => ({default: {get:vi.fn(),request:vi.fn()}}));
afterEach(() => { cleanup(); vi.clearAllMocks(); });

function show(url = '/research-desk') {
  vi.mocked(client.get).mockResolvedValue({data:{cases:[],incoming:[],today:'2026-12-23',coverage:null,
    email_available:false,email_enabled:false,smtp_configured:true}});
  vi.mocked(client.request).mockResolvedValue({data:{ok:true}});
  render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter initialEntries={[url]} future={{v7_startTransition:true,v7_relativeSplatPath:true}}>
      <ResearchDesk />
    </MemoryRouter>
  </QueryClientProvider>);
}

it('only opens an unsent private draft from a symbol link', async () => {
  show('/research-desk?symbol=000333.SZ');
  expect(await screen.findByDisplayValue('000333.SZ')).toBeTruthy();
  expect(screen.getByDisplayValue('2027-01-22')).toBeTruthy();
  expect(client.request).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText('我的判断'),{target:{value:'测试判断'}});
  fireEvent.change(screen.getByLabelText('什么会改变我的判断'),{target:{value:'测试反证'}});
  fireEvent.submit(document.querySelector('.rd-form')!);
  await waitFor(() => expect(client.request).toHaveBeenCalledWith({
    method:'post',url:'/research-desk/cases',
    data:{symbol:'000333.SZ',thesis:'测试判断',contrary:'测试反证',due_on:'2027-01-22'},
  }));
});

it('requires deliberate email verification without auto-subscribing',async () => {
  show();
  fireEvent.click(await screen.findByText('邮件提醒 · 关'));
  fireEvent.click(await screen.findByRole('button',{name:'验证提醒邮箱'}));
  expect(client.request).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText('你的提醒邮箱'),{target:{value:'reader@example.invalid'}});
  fireEvent.submit(document.querySelector('.rd-form')!);
  const code=await screen.findByLabelText('六位验证码');
  fireEvent.change(code,{target:{value:'210001'}});
  fireEvent.submit(document.querySelector('.rd-form')!);
  await screen.findByText('接收每日核对提醒');
  expect(vi.mocked(client.request).mock.calls.map(([config]) => config.url))
    .toEqual(['/research-desk/mail/code','/research-desk/mail/verify']);
});

it('binds only the selected report and exact quote, clearing it on symbol changes', async () => {
  const source = {id:4,title:'2024年年度报告',published:'2025-04-01',announcement_id:'1001',source_url:null};
  const quote = '公司计划实现营业收入增长10%。';
  const options = {versions:[source],groups:[{...source,has_text:true,count:1,
    lines:[{quote,suggestion:'营业收入'}]}]};
  vi.mocked(client.get).mockResolvedValueOnce({data:{cases:[],incoming:[],today:'2026-12-23'}})
    .mockResolvedValueOnce({data:options}).mockResolvedValueOnce({data:options});
  show('/research-desk?symbol=000333.SZ&track=1&report=4');
  fireEvent.click(await screen.findByText(quote));
  expect(screen.getByDisplayValue('营业收入')).toBeTruthy();
  expect(client.get).toHaveBeenCalledWith('/research-desk/targets',{params:{symbol:'000333.SZ',report_id:4}});
  fireEvent.change(screen.getByLabelText('标的代码'),{target:{value:'000001.SZ'}});
  expect(screen.queryByDisplayValue('营业收入')).toBeNull();
  fireEvent.submit(document.querySelector('.rd-form')!);
  expect(client.request).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByText(quote));
  fireEvent.change(screen.getByLabelText('我的判断'),{target:{value:'判断'}});
  fireEvent.change(screen.getByLabelText('什么会改变我的判断'),{target:{value:'反证'}});
  fireEvent.submit(document.querySelector('.rd-form')!);
  await waitFor(() => expect(client.request).toHaveBeenCalledWith({
    method:'post',url:'/research-desk/cases',data:{symbol:'000001.SZ',thesis:'判断',contrary:'反证',
      due_on:'2027-01-22',target:{report_id:4,quote,keyword:'营业收入'}},
  }));
});

function populated(path = '/research-desk') {
  const sample = {due_on:'2027-01-22',created_on:'2026-12-23',reviews:[],shared:[],contrary:'反证',version:1};
  vi.mocked(client.get).mockResolvedValueOnce({data:{today:'2026-12-23',incoming:[],cases:[
    {...sample,id:1,symbol:'AAA',thesis:'长期预期'},
    {...sample,id:2,symbol:'BBB',thesis:'新披露预期',changed:true},
    {...sample,id:3,symbol:'AAA',thesis:'旧预期',archived:true},
  ]}});
  show(path);
}

it('puts changes first and preserves an explicit selection when filtering', async () => {
  populated();
  await screen.findByRole('heading',{name:'新披露预期'});
  fireEvent.click(screen.getByRole('button',{name:/长期预期/}));
  await screen.findByRole('heading',{name:'长期预期'});
  fireEvent.change(screen.getByLabelText('搜索研究记录'),{target:{value:'bbb'}});
  expect(screen.getByRole('heading',{name:'新披露预期'})).toBeTruthy();
  fireEvent.change(screen.getByLabelText('搜索研究记录'),{target:{value:''}});
  expect(screen.getByRole('heading',{name:'长期预期'})).toBeTruthy();
  expect(client.request).not.toHaveBeenCalled();
});

it('resolves archived links by case id without reactivating a record', async () => {
  populated('/research-desk?case=3');
  await screen.findByRole('heading',{name:'旧预期'});
  expect(screen.queryByRole('button',{name:'核对证据'})).toBeNull();
  expect(client.request).not.toHaveBeenCalled();
});

it('offers calendar-day review presets without saving the draft', async () => {
  show('/research-desk?symbol=AAA');
  fireEvent.click(await screen.findByRole('button',{name:'7 天后'}));
  expect(screen.getByDisplayValue('2026-12-30')).toBeTruthy();
  expect(client.request).not.toHaveBeenCalled();
});

it('offers an editable, unsaved hypothesis without replacing the blank path', async () => {
  show();
  fireEvent.click(await screen.findByText('用这个问题起草'));
  const text = screen.getByLabelText('我的判断');
  expect(text).toHaveDisplayValue(/若营业收入同比增长/);
  expect(screen.getByLabelText('什么会改变我的判断')).toHaveDisplayValue(/持平或减少/);
  fireEvent.change(text,{target:{value:'自己修改的判断'}});
  expect(text).toHaveDisplayValue('自己修改的判断');
  fireEvent.click(document.querySelector('.ant-modal-close')!);
  fireEvent.click(screen.getByText('记录第一条判断'));
  expect(screen.getByLabelText('我的判断')).toHaveValue('');
  expect(screen.getByLabelText('什么会改变我的判断')).toHaveValue('');
  expect(client.request).not.toHaveBeenCalled();
});

it('takes an existing user to the outstanding evidence without creating anything', async () => {
  populated();
  fireEvent.click(await screen.findByText('核对待办 · 1'));
  expect(screen.queryByRole('button',{name:/长期预期/})).toBeNull();
  expect(screen.getByRole('heading',{name:'新披露预期'})).toBeTruthy();
  expect(client.request).not.toHaveBeenCalled();
});

it('opens an editable private draft for a reviewed issuer only, without saving',async()=>{
  show('/research-desk?symbol=600779.SH&question=liquor-2025');
  expect(await screen.findByLabelText('标的代码')).toHaveValue('600779.SH');
  const draft=(screen.getByLabelText('我的判断') as HTMLTextAreaElement).value;
  expect(draft).toContain('待验证假设');
  expect(draft).toContain('巨潮公告 1225259544，合并现金流量表第 82 页');
  expect(client.request).not.toHaveBeenCalled();
  fireEvent.submit(document.querySelector('.rd-form')!);
  await waitFor(()=>expect(client.request).toHaveBeenCalledWith(expect.objectContaining({
    method:'post',url:'/research-desk/cases',data:expect.objectContaining({symbol:'600779.SH',thesis:draft}),
  })));
});
it('does not attach the annual report hypothesis to unrelated issuers',async()=>{
  show('/research-desk?symbol=000333.SZ&question=liquor-2025');
  expect(await screen.findByLabelText('我的判断')).toHaveValue('');
  expect(client.request).not.toHaveBeenCalled();
});
