import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import type { NewsArticle } from '@/types/news';
import SourceCheck from '@/pages/News/SourceCheck';
import { sourcePassage } from '@/pages/News/sourcePassage';

vi.mock('@/components/NewsCard',()=>({SOURCE_LABELS:{}}));
afterEach(cleanup);
const claim='甲公司12月30日以2.48亿元收购31.05%股权。';
const original='甲公司12月30日拟以2.48亿元受让31.05%股权。交易完成后不纳入合并报表。';
it('locates a conditional statement without turning intent into proof',()=>{
  expect(sourcePassage('【公告】'+original,'公告',claim,'')).toMatchObject({
    kind:'同篇数字定位 · 仅供查找',line:original.split('。')[0]+'。',
  });
  expect(sourcePassage(original,'公告',claim,'不纳入')?.line).toContain('不纳入');
});
it.each([
  original.replace('12月','2025年12月'),original.replace('亿元','亿美元'), original.replace('亿元','万元'),
  original.replace('12月30日','11月30日'), original.replace('31.05%','131.05%'),
  original.replace('受让','。受让'), original+original, '【公告】','',
  '特斯拉驾驶功能。码头数字化吞吐量。'
])('does not splice or substitute a numeric passage (%#)',text=>{
  expect(sourcePassage(text,'公告',claim,'')).toBeUndefined();
});
function show(extra:Partial<NewsArticle>={}) {
  const item={id:15,title:'公告',source:'x',summary_zh:claim+'另一句话。',...extra} as NewsArticle;
  render(<MemoryRouter><SourceCheck initial item={item} label="来源摘录" original={original} onChange={()=>{}}/></MemoryRouter>);
}
it('shows syndication uncertainty, switches sentences, and does not infer independence',()=>{
  show({duplicate_of:12});
  expect(screen.getByText(/可能同源/)).toBeTruthy();
  expect(screen.getByRole('link')).toHaveAttribute('href','/news/12?check=1');
  fireEvent.click(screen.getByText('2.48亿元'));
  expect(screen.getByRole('searchbox')).toHaveValue('2.48亿元');
  fireEvent.click(screen.getByText('下一句'));
  expect(screen.getByRole('searchbox')).toHaveValue('');
  expect(screen.getByText('另一句话。')).toBeTruthy();
  expect(screen.getByText(/未定位到对应原句/)).toBeTruthy();
  expect(screen.queryByText(/甲公司/)).toBeNull();
});
it('does not expose body, summary or unsafe links for a title-only source',()=>{
  show({link_only:true,url:'javascript:void(0)'});
  expect(screen.queryByText(/甲公司/)).toBeNull();
  expect(screen.queryByRole('link')).toBeNull();
  expect(screen.getByText(/未收录可核对/)).toBeTruthy();
});

it('navigates repeated terms without adding sources or changing the claim',()=>{
  const text='公司2024年流入。公司2025年流出。';
  expect(sourcePassage(text,'标题','公司','公司',1)).toMatchObject({line:'公司2025年流出。',count:2});
  expect(sourcePassage(text,'标题','公司','公司',2)?.line).toContain('2024');
});
