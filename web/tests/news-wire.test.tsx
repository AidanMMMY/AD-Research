import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import { ArticleReading, EvidenceNote } from '@/components/ArticleReading';
import type { NewsArticle } from '@/types/news';

afterEach(cleanup);

const one = {
  id: 7, title: '财联社1月2日电，测试港口恢复通航。', source: 'cls',
  language: 'zh', content_quality: 'wire_line', evidence_status: 'flash',
} as NewsArticle;

it('keeps the single dispatch in the heading without prompting for a non-existent article', () => {
  const {container} = render(<><h1>{one.title}</h1><EvidenceNote item={one}/>
    <ArticleReading item={one} actions={<button>尝试读取正文</button>}/></>);
  expect(screen.getAllByText(one.title)).toHaveLength(1);
  expect(screen.getByText(/单句快讯/)).toBeTruthy();
  expect(container.textContent).not.toMatch(/尝试读取正文|仅线索|暂无可读原文|未能提取/);
});

it('does not give regular missing articles the same exception', () => {
  const item = {...one, source:'other', content_quality:'title_only', evidence_status:'lead_only' as const};
  render(<><EvidenceNote item={item}/><ArticleReading item={item}/></>);
  expect(screen.queryByText(/单句快讯/)).toBeNull();
  expect(screen.getByText(/仅有标题/)).toBeTruthy();
});
