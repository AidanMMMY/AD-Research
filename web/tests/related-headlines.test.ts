import { it, expect } from 'vitest';
import { groupHeadlines } from '@/pages/News/replay';
import type { NewsArticle } from '@/types/news';

it('only joins near duplicates with a known common root in a short window',()=>{
  const rows=[{id:7,duplicate_of:3},{id:5,duplicate_of:3},{id:4},{id:3},{id:2,duplicate_of:3}]
    .map(row=>({...row,published_at:row.id===2?'2026-01-10':'2026-02-03'} as NewsArticle));
  const {articles,groups}=groupHeadlines(rows);
  expect(articles.map(a=>a.id)).toEqual([7,4,2]);
  expect(groups.get(7)?.map(a=>a.id)).toEqual([5,3]);
});
