import { describe, it, expect, afterEach } from 'vitest';
import React from 'react';
import { cleanup, render, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { ArticleReading, articleText } from '@/components/ArticleReading';
import NewsPreview from '@/components/NewsPreview';
import type { NewsArticle } from '@/types/news';

// vitest.config 设了 globals:false，@testing-library 的自动 cleanup
// 不生效——必须手动清，否则上一个用例的渲染结果会污染后面的查询。
afterEach(cleanup);

// jsdom 没有 matchMedia，antd 组件依赖它。
if (!window.matchMedia) {
  window.matchMedia = ((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia;
}

function makeArticle(overrides: Partial<NewsArticle> = {}): NewsArticle {
  return {
    id: 5315156,
    source: 'global_donga',
    url: 'https://example.com/a/5315156',
    market: 'us',
    language: 'ko',
    title: '김숙, 톱스타 실체 폭로',
    title_zh: '金淑爆料顶级明星真面目',
    summary_zh: null,
    body: null,
    summary: null,
    author: null,
    published_at: '2026-08-02T15:27:48+00:00',
    fetched_at: '2026-08-02T15:29:41+00:00',
    engagement: {},
    sentiment_score: null,
    sentiment_label: null,
    sentiment_confidence: null,
    sentiment_drivers: null,
    event_category: null,
    importance: null,
    symbols: [],
    full_content: '코미디언 김숙이 과거 한 톱스타의 태도를 언급했다.',
    full_content_fetched_at: '2026-08-02T15:29:41+00:00',
    translated_zh: '喜剧演员金淑提到了过去一位顶级明星的态度。',
    translation_generated_at: '2026-08-02T15:31:49+00:00',
    ai_cleanup_status: null,
    ai_cleaned_at: null,
    ...overrides,
  };
}

const noop = () => {};

function renderPreview(article: NewsArticle) {
  return render(
    <MemoryRouter>
      <NewsPreview id="preview" article={article} onClose={noop} onReadFull={noop} onPickSymbol={noop} />
    </MemoryRouter>,
  );
}

describe('NewsPreview 双语渲染', () => {
  it('译文默认可读，保留来源标题', () => {
    const { getByText, queryByText } = renderPreview(makeArticle());
    // 原文标题次行
    expect(getByText(/原文标题：김숙, 톱스타 실체 폭로/)).toBeTruthy();
    // 正文默认中文译文，原文默认不渲染
    expect(getByText(/喜剧演员金淑提到了过去一位顶级明星的态度/)).toBeTruthy();
    expect(queryByText(/코미디언 김숙이 과거/)).toBeNull();
    // 语言切换条存在
    expect(getByText('中文译文')).toBeTruthy();
    expect(getByText('KO 原文')).toBeTruthy();
  });

  it('切到「原文」后显示原始 full_content', () => {
    const { getByText, queryByText } = renderPreview(makeArticle());
    fireEvent.click(getByText('KO 原文'));
    expect(getByText(/코미디언 김숙이 과거/)).toBeTruthy();
    expect(queryByText(/喜剧演员金淑提到了过去一位顶级明星的态度/)).toBeNull();
  });

  it('无译文非中文：显示暂无中文译文提示且原文仍可见（无空白面板）', () => {
    const { getByText } = renderPreview(
      makeArticle({ translated_zh: null, title_zh: null }),
    );
    expect(getByText(/暂无中文译文，当前显示原文/)).toBeTruthy();
    // 原文标题与原文正文仍然可见
    expect(getByText(/코미디언 김숙이 과거/)).toBeTruthy();
  });

  it('中文文章：不出现语言切换条与翻译提示', () => {
    const { queryByText } = renderPreview(
      makeArticle({
        language: 'zh',
        title: '测试中文标题',
        title_zh: null,
        translated_zh: null,
        full_content: '中文正文内容',
      }),
    );
    expect(queryByText('中文译文')).toBeNull();
    expect(queryByText(/中文译文尚未就绪/)).toBeNull();
  });
});

it('正文先于清理标记到达时直接阅读，不推测后台任务', () => {
  const view = renderPreview(makeArticle({ translated_zh: null, ai_cleanup_status: null }));
  expect(view.getByText('已收录正文')).toBeTruthy();
  expect(view.queryByText(/翻译进行中|尚未抓取正文|正在翻译/)).toBeNull();
});

it('正文更新后旧译文保留可选，默认展示最新原文', () => {
  const view = renderPreview(makeArticle({ full_content_fetched_at: '2026-08-03T00:00:00Z' }));
  expect(view.getByText(/可能只覆盖摘录/)).toBeTruthy();
  expect(view.getByText(/코미디언 김숙이 과거/)).toBeTruthy();
  fireEvent.click(view.getByText('中文译文'));
  expect(view.getByText(/喜剧演员金淑/)).toBeTruthy();
});

it('提取失败时只展示摘录，原文入口过滤危险协议', () => {
  const view = renderPreview(makeArticle({ url: 'javascript:void(0)', translated_zh:null,
    ai_cleanup_status: 'failed', body: '来源的短摘要' }));
  expect(view.getByText('来源摘录')).toBeTruthy();
  expect(view.getByText('来源的短摘要')).toBeTruthy();
  expect(view.queryByText(/코미디언 김숙이 과거|已收录正文|来源网站/)).toBeNull();
});

it('限制预览长度，区分外部原文和站内详情，不创建遮罩或加载外部图片', () => {
  const view = renderPreview(makeArticle({ translated_zh: '![封面](https://example.com/pic) ' + '重要信息'.repeat(300) + '尾注' }));
  expect(view.queryByRole('dialog')).toBeNull();
  expect(view.queryByRole('img')).toBeNull();
  expect(view.queryByText(/尾注/)).toBeNull();
  expect(view.getByText(/节选/)).toBeTruthy();
  expect(view.getByRole('link', {name:/站内详情/}).getAttribute('href')).toBe('/news/5315156');
  expect(view.getByRole('link', {name:/来源网站/}).getAttribute('target')).toBe('_blank');
});

it('加载失败仍可前往站内详情并用 Escape 收起', () => {
  let closed = false;
  const view = render(<MemoryRouter><NewsPreview article={makeArticle()} id="story" failed
    onReadFull={noop} onClose={() => { closed = true; }} /></MemoryRouter>);
  expect(view.getByRole('alert')).toBeTruthy();
  fireEvent.keyDown(view.getByRole('link', {name:/站内详情/}), {key:'Escape'});
  expect(closed).toBe(true);
});

it('已展开的旧译文遇到新正文时切回原文，新译文到达后可读', () => {
  const original = makeArticle();
  const view = renderPreview(original);
  const refresh = (article: NewsArticle) => view.rerender(
    <MemoryRouter>
      <NewsPreview id="preview" article={article} onClose={noop} onReadFull={noop} onPickSymbol={noop} />
    </MemoryRouter>,
  );
  const revised = { ...original, full_content: 'Updated report', full_content_fetched_at: '2026-08-03T01:00:00Z' };
  refresh(revised);
  expect(view.getByText('Updated report')).toBeTruthy();
  fireEvent.click(view.getByText('中文译文'));
  expect(view.getByText(/喜剧演员金淑/)).toBeTruthy();
  fireEvent.click(view.getByText('KO 原文'));
  refresh({ ...revised, translated_zh: '完整新报道', translation_generated_at: '2026-08-03T01:02:00Z' });
  expect(view.getByText('完整新报道')).toBeTruthy();
  expect(view.queryByText(/可能只覆盖摘录/)).toBeNull();
});

it('preserves audio and video source boundaries for notes and cached translations', () => {
  const item = makeArticle({ source: 'pod_example' });
  const view = render(<ArticleReading item={item}/>);
  expect(view.getByText(/播客说明译文/)).toBeVisible();
  expect(view.getByText(/未核验音视频逐字稿/)).toBeVisible();
  expect(articleText({...item, source: 'yt_example'}).label).toBe('视频说明');
  expect(articleText({...item, full_content:null}).label).toBe('暂无可读原文');
  expect(articleText({...item, source:'article',full_content_fetched_at:null}).label).toBe('来源文本');
});
