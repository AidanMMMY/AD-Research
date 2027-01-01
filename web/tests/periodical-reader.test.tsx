import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import YanhuangArchive from '@/pages/News/YanhuangArchive';

const api=vi.hoisted(()=>({get:vi.fn(),post:vi.fn()}));
vi.mock('@/api/client',()=>({default:api}));
vi.mock('@/stores/auth',()=>({useAuthStore:(fn:(v:unknown)=>unknown)=>fn({user:{id:31},session:1})}));

afterEach(()=>{cleanup();vi.clearAllMocks();vi.restoreAllMocks();});
function start() {
  HTMLElement.prototype.scrollIntoView=vi.fn();
  URL.createObjectURL=vi.fn(()=> 'blob:example');
  URL.revokeObjectURL=vi.fn();
  const qc=new QueryClient();
  return render(<MemoryRouter initialEntries={['/deep-reading?view=yanhuang&year=2016']}>
    <QueryClientProvider client={qc}><YanhuangArchive/></QueryClientProvider>
  </MemoryRouter>);
}

it('searches on explicit submission only and returns to the same result after paging',async()=>{
  api.get.mockImplementation(async(url:string)=>({data:url.endsWith('/catalog')?
    {revision:'20270102-1',issues:[{id:'2016-07',pages:100,readable:95,ocr:0}]}:
    url.endsWith('/image')?new Blob():{body:'文字层示例',heading:'题名'}}));
  api.post.mockResolvedValue({data:{total:1,limit:12,items:[
    {issue:'2016-07',n:90,heading:'',before:'示例',match:'关键词',after:'摘要'},
  ]}});
  start();
  const input=await screen.findByLabelText('原刊全文关键词');
  fireEvent.change(input,{target:{value:'关键词'}});
  expect(api.post).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('搜全文'));
  const result=(await screen.findByText('关键词')).closest('button')!;
  fireEvent.click(result);
  await screen.findByAltText('2016 年第 7 期 · PDF 第 90 页');
  fireEvent.click(screen.getByText('读文字'));
  await screen.findByText('文字层示例');
  fireEvent.click(screen.getAllByText('下一页')[0]);
  await waitFor(()=>expect(api.get).toHaveBeenCalledWith('/yanhuang/20270102-1/2016-07/91',expect.anything()));
  fireEvent.click(screen.getAllByText('返回检索')[0]);
  await waitFor(()=>expect(document.activeElement).toBe(result));
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(URL.revokeObjectURL).toHaveBeenCalled();
});

it('retains the public catalogue without a private library',async()=>{
  api.get.mockResolvedValue({data:{revision:null,issues:[]}});
  start();
  await waitFor(()=>expect(api.get).toHaveBeenCalledTimes(1));
  expect(screen.queryByLabelText('原刊全文关键词')).toBeNull();
  expect(screen.getByText('144 条')).toBeTruthy();
  expect(api.post).not.toHaveBeenCalled();
});

it('keeps institutional reprints out of the PDF count and opens text without a facsimile', async()=>{
  const item={id:'2016-10',title:'专题上篇',posted:'2017-02-15',source:'https://example.org/'};
  api.get.mockImplementation(async(url:string)=>({data:url.endsWith('/catalog')?
    {revision:'20270102-1',issues:[{id:'2016-07',pages:100,readable:95,ocr:0}],reprints:[item]}:
    {...item,body:'专题上篇\n\n正文待续'}}));
  api.post.mockResolvedValue({data:{total:0,limit:12,items:[],reprints:[{id:item.id,before:'',match:'正文',after:'待续'}]}});
  start();
  const input=await screen.findByLabelText('原刊全文关键词');
  fireEvent.change(input,{target:{value:'正文'}});
  fireEvent.click(screen.getByText('搜全文'));
  const button=(await screen.findByText('正文')).closest('button')!;
  expect(screen.getByText('整期原刊没有命中。')).toBeTruthy();
  fireEvent.click(button);
  await screen.findByText('正文待续');
  expect(screen.queryByText('读文字')).toBeNull();
  expect(screen.getByText(/核对转载原文/).getAttribute('href')).toBe(item.source);
  fireEvent.click(screen.getAllByText('返回检索')[0]);
  await waitFor(()=>expect(document.activeElement).toBe(button));
});
