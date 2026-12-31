import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it } from 'vitest';
import { RecordText, RecordLinks } from '@/pages/ResearchDesk/RecordLinks';

const original = 'https://static.cninfo.com.cn/finalpage/2026-04-30/1225259501.PDF';
const sample = '判断不变\n\n白酒核对 · 600779.SH · 巨潮公告 1225259501 · 2026-04-30 披露\n材料\n' + original;
afterEach(cleanup);

it('separates a saved judgment from the exact historical document and its pages', () => {
  render(<MemoryRouter><RecordText text={sample} symbol="600779.SH"/>
    <RecordLinks text={sample} symbol="600779.SH"/></MemoryRouter>);
  expect(screen.getByText('判断不变')).toBeVisible();
  expect(screen.getByText('查看当时保存的材料')).toBeVisible();
  expect(screen.getByText('一季报第 12 页 ↗')).toHaveAttribute('href',original+'#page=12');
});

it.each([['603369.SH',sample],['600779.SH',sample + '?bad'],['600779.SH',sample.replace('https:','javascript:')]])(
  'does not trust a pasted reference or cross-company text for %s', (symbol,text) => {
    render(<MemoryRouter><RecordLinks text={text} symbol={symbol}/></MemoryRouter>);
    expect(document.querySelector('a:not([href^="/"])')).toBeNull();
  });
