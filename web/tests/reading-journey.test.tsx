import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import DeepReading from '@/pages/News/DeepReading';
import Intelligence from '@/pages/News/Intelligence';
import OnboardingTour, {FirstVisitHint} from '@/components/OnboardingTour';

const api=vi.hoisted(()=>({get:vi.fn(),post:vi.fn()}));
vi.mock('@/api/client',()=>({default:api}));
vi.mock('@/hooks/useBreakpoint',()=>({useIsMobile:()=>false}));
afterEach(()=>{
  cleanup();
  window.history.replaceState(null,'');
  localStorage.clear();
  vi.restoreAllMocks();
  vi.resetAllMocks();
});

function Detail() {
  const navigate=useNavigate();
  return <button onClick={()=>navigate(-1)}>返回上一页</button>;
}

function read(path:string) {
  const article={id:55,title:'库存与回款',body:'仅供隔离测试',source:'sample',
    published_at:'2026-12-29T08:00:00Z',symbols:[],read:true,bookmarked:false};
  api.get.mockImplementation(async url=>{
    if(url==='/learning/topics') return {data:{topics:[{topic:'industry',count:42}]}};
    if(url==='/news/reading-desk') return {data:{items:[{...article,summary_zh:'回款情况'}]}};
    const bookmarks=url==='/learning/bookmarks';
    const items=bookmarks && !article.bookmarked ? [] : [article];
    return {data:{items,total:items.length}};
  });
  api.post.mockImplementation(async()=>{
    article.bookmarked=true;
    return {data:{bookmarked:true}};
  });
  render(<QueryClientProvider client={new QueryClient({defaultOptions:{queries:{staleTime:60000}}})}>
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/deep-reading" element={<DeepReading/>}/>
        <Route path="/intelligence" element={<Intelligence/>}/>
        <Route path="/news/:id" element={<Detail/>}/>
      </Routes>
    </MemoryRouter>
  </QueryClientProvider>);
}

it('keeps the reading filters through the empty-bookmark path and refreshes a cached empty collection on save',async()=>{
  read('/intelligence?view=bookmarks&topic=industry&difficulty=advanced');
  const link=await screen.findByRole('link',{name:/浏览深度阅读/});
  expect(link).toHaveAttribute('href','/deep-reading?topic=industry&difficulty=advanced');
  fireEvent.click(link);
  const save=await screen.findByRole('button',{name:/收藏（稍后读）/});
  expect(screen.getByRole('button',{name:'行业研究'})).toHaveAttribute('aria-pressed','true');
  expect(screen.queryByText('42')).toBeNull();
  expect(api.post).not.toHaveBeenCalled();
  fireEvent.click(save);
  await screen.findByRole('button',{name:'取消收藏'});
  fireEvent.click(screen.getByRole('link',{name:'深读收藏'}));
  expect(await screen.findByRole('button',{name:'库存与回款'})).toBeVisible();
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(api.post).toHaveBeenCalledWith('/learning/articles/55/bookmark');
});

it('restores the active deep-reading card, expansion and filters after opening the article',async()=>{
  read('/intelligence?view=deep&topic=industry&difficulty=advanced');
  fireEvent.click(await screen.findByRole('button',{name:'库存与回款'}));
  fireEvent.click(screen.getByRole('link',{name:/站内详情/}));
  fireEvent.click(screen.getByRole('button',{name:'返回上一页'}));
  await waitFor(()=>expect(screen.getByRole('button',{name:'库存与回款'})).toHaveFocus());
  expect(screen.getByRole('button',{name:'库存与回款'})).toHaveAttribute('aria-expanded','true');
  expect(screen.getByRole('button',{name:'进阶'})).toHaveAttribute('aria-pressed','true');
  expect(api.post).not.toHaveBeenCalled();
});

it('returns to the same article in the side-by-side selection',async()=>{
  read('/intelligence?view=compare&read=55&q=回款');
  fireEvent.click(await screen.findByRole('link',{name:'查看报道'}));
  fireEvent.click(screen.getByRole('button',{name:'返回上一页'}));
  await waitFor(()=>expect(screen.getByRole('link',{name:'查看报道'})).toHaveFocus());
  expect(screen.getByRole('searchbox')).toHaveValue('回款');
  expect(api.post).not.toHaveBeenCalled();
});

it('does not launch a tour on first visit and keeps the explicit walkthrough available',async()=>{
  // jsdom lacks the scrollbar pseudo-element queried by the Ant Design portal.
  const computed = window.getComputedStyle.bind(window);
  vi.spyOn(window,'getComputedStyle').mockImplementation(node=>computed(node));
  const mount=()=>render(<MemoryRouter initialEntries={['/dashboard']}>
    <FirstVisitHint accountId={77}/><OnboardingTour/>
  </MemoryRouter>);
  mount();
  expect(screen.getByText(/初次使用/)).toBeVisible();
  expect(screen.queryByText('跳过引导')).toBeNull();
  cleanup();
  mount();
  expect(screen.queryByText(/初次使用/)).toBeNull();
  act(()=>{window.dispatchEvent(new CustomEvent('ad-research:reopen-onboarding'));});
  expect(await screen.findByText(/打开标的库/)).toBeVisible();
  fireEvent.click(screen.getByText('跳过引导'));
  await waitFor(()=>expect(screen.queryByText('跳过引导')).toBeNull());
});
