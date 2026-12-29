import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';
import Evidence from '@/pages/CninfoReports/Evidence';
import PrivateCopy from '@/pages/ResearchReports/PrivateCopy';
import type { CninfoReportDetail } from '@/types/cninfoReport';

const api=vi.hoisted(()=>({get:vi.fn(),post:vi.fn()}));
vi.mock('@/api/client',()=>({default:api}));
vi.mock('@/api/cninfoReportApi',()=>({cninfoReportApi:{search:async (_id:number,q:string)=>({data:[{page:7,excerpt:q+'的原文'}]})}}));
afterEach(()=>{cleanup();vi.clearAllMocks();});
it('keeps several selected fields from one issuer without automatic AI calls',async ()=>{
  const report={ts_code:'600000.SH',id:1,announcement_id:11,evidence:{has_text:true,indexed:true,text_chars:100}} as unknown as CninfoReportDetail;
  render(<MemoryRouter><QueryClientProvider client={new QueryClient()}><Evidence report={report}/></QueryClientProvider></MemoryRouter>);
  for(const term of ['主要客户','研发投入']){
    fireEvent.click(screen.getByRole('button',{name:term}));
    fireEvent.click(await screen.findByText('选入公司资料'));
  }
  expect(screen.getByText(/已选 2/)).toBeVisible();
  fireEvent.click(screen.getAllByText('移除')[0]);
  expect(screen.getByText(/已选 1/)).toBeVisible();
  expect(api.post).not.toHaveBeenCalled();
});
it('searches one private version on demand and jumps to the right page',async ()=>{
  api.get.mockImplementation((_path,config)=>({data:{copy_id:3,page:config.params.page,pages:12,sha256:'a',content:'本页'+config.params.page}}));
  api.post.mockResolvedValue({data:{pages:[6]}});
  render(<PrivateCopy reportId={21}/>);
  fireEvent.click(screen.getByText('查询个人归档'));
  const input=await screen.findByLabelText('检索我的研报原件');
  fireEvent.change(input,{target:{value:'业绩'}});
  fireEvent.click(screen.getByRole('button',{name:/查.*找/}));
  fireEvent.click(await screen.findByText('第 6 页'));
  expect(await screen.findByText('本页6')).toBeVisible();
  expect(api.post.mock.calls[0].slice(0,2)).toEqual(['/research-reports/21/private-copy/3/search',{query:'业绩'}]);
});
