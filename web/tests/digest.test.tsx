/**
 * 每日研报（B6）前端测试（2026-08-02）。
 *
 * 后端 API 并行开发中，全部 mock @/api/digest 的 digestApi 层，
 * 契约以 api/digest.ts 顶部注释为准（/digest /latest /latest/summary /by-date）。
 *
 * 覆盖：
 *  - DigestSummaryCard：有报告（标题+日期+摘要+查看研报）/ 404 空态；
 *  - Digest 页：partial 徽章「部分完成」+ markdown 章节冒烟 + 目录锚点；
 *  - Digest 页：?date= 404 空态「暂无该日研报」+「查看最近一篇」回落到 latest。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import React from 'react';
import { cleanup, fireEvent, render, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import Coverage from '@/pages/Digest/Coverage';
import DigestSummaryCard from '@/components/DigestSummaryCard';
import Digest, { splitContent } from '@/pages/Digest';
import { digestApi } from '@/api/digest';
import type { DigestLatestSummary, DigestReport } from '@/api/digest';

vi.mock('@/api/digest', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/digest')>();
  return {
    ...actual,
    digestApi: {
      getList: vi.fn(),
      getLatest: vi.fn(),
      getReading: vi.fn().mockResolvedValue({ data: null }),
      getLatestSummary: vi.fn(),
      getByDate: vi.fn(),
    },
  };
});

// vitest globals=false，RTL 自动 cleanup 不生效，手动清
afterEach(cleanup);

// jsdom 无 matchMedia，antd 组件依赖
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

// jsdom 未实现 scrollIntoView，目录锚点点击会调它
if (!Element.prototype.scrollIntoView) {
  Element.prototype.scrollIntoView = () => {};
}

const mocked = vi.mocked(digestApi);

beforeEach(() => {
  mocked.getList.mockResolvedValue({data:{items:[],total:0}} as never);
});

const SUMMARY: DigestLatestSummary = {
  id: 7,
  report_date: '2026-08-02',
  title: '隔夜美股创新高，A 股关注北向回流',
  status: 'success',
  summary_md: '## 要点\n- 标普 500 收涨 1.2%\n- 美债 10Y 回落至 4.1%\n- 北向资金净流入 80 亿',
  content_chars: 5432,
};

const REPORT: DigestReport = {
  id: 7,
  report_date: '2026-08-02',
  title: '隔夜美股创新高，A 股关注北向回流',
  status: 'partial',
  summary_md: '- 标普 500 收涨 1.2%\n- 北向资金净流入 80 亿',
  content_md:
    '开场段落：隔夜海外风险偏好回升。\n\n## 全球市场\n美股三大指数齐涨。\n\n## 宏观数据\n美债收益率回落。\n\n## 资金流\n北向净流入 80 亿。',
  // 分节契约（2026-10-25 对齐后端 generator）：status 只有
  // 'success' | 'failed'，且没有 retries 字段。
  sections_json: [
    { key: 'global', title: '全球市场', status: 'success', chars: 1200 },
    { key: 'macro', title: '宏观数据', status: 'failed', chars: 300 },
    { key: 'flow', title: '资金流', status: 'success', chars: 900 },
  ],
  llm_model: 'minimax-m3',
  finished_at: '2026-08-02T22:30:00+00:00',
};

const notFoundError = () => ({ response: { status: 404 } });

function renderWithProviders(ui: React.ReactElement, initialEntry = '/digest') {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[initialEntry]}>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('DigestSummaryCard', () => {
  beforeEach(() => vi.clearAllMocks());

  it('有报告：标题 + 日期 + 摘要前 3 行 + 阅读全文入口', async () => {
    mocked.getLatestSummary.mockResolvedValue({ data: SUMMARY } as any);
    const { getByText, getByRole } = renderWithProviders(<DigestSummaryCard />);
    await waitFor(() => {
      expect(getByText('隔夜美股创新高，A 股关注北向回流')).toBeTruthy();
    });
    expect(getByText(/2026-08-02/)).toBeTruthy();
    // 摘要拍平为纯文本（markdown 记号已去除）
    expect(getByText(/标普 500 收涨 1.2%/)).toBeTruthy();
    expect(getByText('查看研报')).toBeTruthy();
    expect(
      getByRole('link', { name: /阅读每日研报全文：隔夜美股创新高/ }),
    ).toHaveAttribute('href', '/digest?date=2026-08-02');
  });

  it('keeps the same cover and saved pause choice across updates without opening the report', async () => {
    mocked.getLatestSummary.mockResolvedValue({ data: SUMMARY } as any);
    const first = renderWithProviders(<DigestSummaryCard />);
    const graphic = first.container.querySelector('svg[data-entrance="cover"]');
    const control = first.getByRole('button', {name:'暂停研报封面动画'});
    expect(control.closest('a')).toBeNull();
    fireEvent.click(control);
    await first.findByText('查看研报');
    expect(first.container.querySelector('svg[data-entrance="cover"]')).toBe(graphic);
    expect(control).toHaveAccessibleName('继续研报封面动画');
    first.unmount();
    const again = renderWithProviders(<DigestSummaryCard />);
    const resume = again.getByRole('button', {name:'继续研报封面动画'});
    expect(resume.closest('section')).toHaveAttribute('data-orbit-paused','true');
    fireEvent.click(resume);
    expect(resume.closest('section')).toHaveAttribute('data-orbit-paused','false');
  });

  it('404（无报告）：展示发布计划，不推断任务正在运行', async () => {
    mocked.getLatestSummary.mockRejectedValue(notFoundError());
    const { getByText, queryByText } = renderWithProviders(<DigestSummaryCard />);
    await waitFor(() => {
      expect(getByText(/暂无研报，计划每日 6:30 生成/)).toBeTruthy();
    });
    expect(queryByText('查看研报')).toBeNull();
  });
});

describe('splitContent', () => {
  it('剥掉 intro 里残留的一级标题行（旧数据双标题防御，2026-08-21）', () => {
    // 2026-08-21 前入库的 content_md 以 `# {title}` H1 开头，hero 卡
    // 已渲染 title → 不剥会在正文区再显示一次标题
    const md = '# 2026-08-02 每日综合研报\n\n开场段落：风险偏好回升。\n\n## 全球市场\n美股齐涨。';
    const { intro, sections } = splitContent(md);
    expect(intro).toBe('开场段落：风险偏好回升。');
    expect(sections).toHaveLength(1);
    expect(sections[0].title).toBe('全球市场');
    expect(sections[0].body).toBe('美股齐涨。');
  });

  it('无 H1 时 intro 原样保留；章节正文内的 # 行不剥', () => {
    const md = '开场段落。\n\n## 全球市场\n# 这是正文里的行\n正文。';
    const { intro, sections } = splitContent(md);
    expect(intro).toBe('开场段落。');
    expect(sections[0].body).toContain('# 这是正文里的行');
  });

  it('连续多个 H1 + 空行全剥', () => {
    const md = '# 标题一\n# 标题二\n\n\n## 章节\n正文。';
    const { intro, sections } = splitContent(md);
    expect(intro).toBe('');
    expect(sections).toHaveLength(1);
  });
});

describe('Digest 页', () => {
  beforeEach(() => vi.clearAllMocks());

  it('旧数据（content_md 自带 # 标题 H1）：标题只显示一次，不出双标题', async () => {
    // 回归：2026-08-21 前 generator 把 `# {title}` 焊进 content_md，
    // hero 卡 + 正文 intro 双重渲染（用户截图实锤）。服务端清洗 + splitContent
    // 防御后，即使拿到旧格式数据页面也只显示一次标题。
    const LEGACY: DigestReport = {
      ...REPORT,
      title: '2026-08-02 每日综合研报',
      content_md:
        '# 2026-08-02 每日综合研报\n\n## 全球市场\n美股三大指数齐涨。\n\n## 宏观数据\n美债收益率回落。',
    };
    mocked.getLatest.mockResolvedValue({ data: LEGACY } as any);
    const { getAllByText } = renderWithProviders(<Digest />);
    await waitFor(() => {
      expect(getAllByText('2026-08-02 每日综合研报')).toHaveLength(1);
    });
    // 正文区没有任何一级标题元素
    expect(document.querySelector('.digest-body h1')).toBeNull();
    expect(document.querySelector('.digest-body__intro')).toBeNull();
  });

  it('partial 报告：徽章「部分完成」+ markdown 章节 + 目录锚点', async () => {
    mocked.getLatest.mockResolvedValue({ data: REPORT } as any);
    const { getByText, getAllByText } = renderWithProviders(<Digest />);
    await waitFor(() => {
      expect(getByText('部分完成')).toBeTruthy();
    });
    // 标题与摘要
    expect(getByText('隔夜美股创新高，A 股关注北向回流')).toBeTruthy();
    // markdown 正文按 ## 切章渲染
    expect(getByText('美股三大指数齐涨。')).toBeTruthy();
    expect(getByText('北向净流入 80 亿。')).toBeTruthy();
    // 目录（移动端 details + 桌面端 aside 各渲染一份）
    expect(getAllByText('全球市场').length).toBeGreaterThanOrEqual(2);
    // 章节锚点 id 存在，可滚动定位
    expect(document.getElementById('digest-sec-0')).toBeTruthy();
    expect(document.getElementById('digest-sec-2')).toBeTruthy();
    // 失败章节在目录里有状态点（分节只有 success/failed 两种状态）
    expect(document.querySelector('.digest-toc__dot--failed')).toBeTruthy();
  });

  it('?date= 404：空态「暂无该日研报」+「查看最近一篇」回落 latest', async () => {
    mocked.getByDate.mockRejectedValue(notFoundError());
    mocked.getLatest.mockResolvedValue({ data: REPORT } as any);
    const { getByText, findByText } = renderWithProviders(
      <Digest />,
      '/digest?date=2026-08-01',
    );
    // 空态（PageHeader 描述也含「每日 6:30 发布」，用 getAllByText）
    expect(await findByText('暂无该日研报')).toBeTruthy();
    expect(getByText(/请稍后再来/)).toBeTruthy();
    // 点击「查看最近一篇」→ 清掉 date 参数 → 走 latest
    fireEvent.click(getByText('查看最近一篇'));
    await waitFor(() => {
      expect(mocked.getLatest).toHaveBeenCalled();
    });
    await findByText('部分完成');
  });
});

it('separates coverage from successful editorial sections and renders Beijing cutoff', async () => {
  const report = { ...REPORT, llm_model: null,
    sections_json: REPORT.sections_json.map(s => ({ ...s, status: 'success' as const })),
    data_snapshot_json: {
      edition: 'public_data_review', snapshot_at: '2026-12-25 13:57:51.423827+08:00',
      package_rows: { news: 0, sentiment: 0, sellside: 0 },
      degraded: ['rated_news','sentiment','sellside'],
    } };
  mocked.getLatest.mockResolvedValue({ data: report } as never);
  const view = renderWithProviders(<Digest />);
  expect(await view.findByText('部分完成')).toBeTruthy();
  expect(view.getByText('3 节正文齐全')).toBeTruthy();
  expect(view.getByText('数据覆盖不足 · 重要度 ≥ 3 的资讯、公开样本近 3 日情绪、券商研报')).toBeTruthy();
  expect(view.getByText('数据截至北京时间 2026-12-25 13:57')).toBeTruthy();
  expect(view.getByText(/未使用自动模型撰稿/)).toBeTruthy();
  expect(view.queryByText(/生成失败/)).toBeNull();
});

it('distinguishes total generation failure even when metadata reports partial', async () => {
  mocked.getLatest.mockResolvedValue({ data: { ...REPORT, llm_model: null,
    sections_json: REPORT.sections_json.map(s => ({ ...s, status: 'failed' })) } } as never);
  const view = renderWithProviders(<Digest />);
  expect(await view.findByText('全部 3 节生成失败，暂无有效正文')).toBeTruthy();
  expect(view.queryByText(/未使用自动模型撰稿/)).toBeNull();
});

it('前后篇按照实际归档跨过缺报日期', async () => {
  mocked.getLatest.mockResolvedValue({data:REPORT} as never);
  mocked.getByDate.mockResolvedValue({data:{...REPORT,report_date:'2026-07-30'}} as never);
  mocked.getList.mockResolvedValue({data:{items:[{report_date:'2026-08-02'},{report_date:'2026-07-30'}],total:2}} as never);
  const view = renderWithProviders(<Digest />);
  const previous = await view.findByLabelText('上一篇');
  await waitFor(() => expect(previous).toHaveProperty('disabled',false));
  expect(view.getByLabelText('下一篇')).toHaveProperty('disabled',true);
  fireEvent.click(previous);
  await waitFor(() => expect(mocked.getByDate).toHaveBeenCalledWith('2026-07-30'));
});

it('公开数据版标明采集时间并区分自动分析与人工补充', async () => {
  const report = { ...REPORT, llm_model: null,
    sections_json: REPORT.sections_json.filter(s => s.status === 'success'),
    data_snapshot_json: { edition: 'public_data_brief', snapshot_at: '2026-12-25T22:31:00+00:00' } };
  mocked.getLatest.mockResolvedValue({ data: report } as never);
  const view = renderWithProviders(<Digest />);
  expect(await view.findByText(/公开数据版 · 自动分析未开放/)).toBeTruthy();
  expect(view.getByText('采集于北京时间 2026-12-26 06:31')).toBeTruthy();
  expect(view.queryByText(/补充版|未通过全部完整性检查/)).toBeNull();
});

it('M3 补生成分别展示资讯窗口、采集时间和资料缺口', async () => {
  mocked.getLatest.mockResolvedValue({ data: { ...REPORT,
    sections_json: REPORT.sections_json.map(s => ({ ...s, status: 'success' })),
    summary_md: '**核心结论：证据有限。**A股仍需观察。',
    data_snapshot_json: { edition: 'm3_daily', repaired: true, coverage_gaps: ['sellside'],
      snapshot_at: '2026-12-26T09:15:00+00:00', window_end: '2026-12-26T06:30:00+08:00' } } } as never);
  const view = renderWithProviders(<Digest />);
  expect(await view.findByText('资讯截至北京时间 2026-12-26 06:30')).toBeTruthy();
  expect(view.getByText('采集于北京时间 2026-12-26 17:15')).toBeTruthy();
  expect(view.getByText(/当日补生成/)).toBeTruthy();
  expect(view.getByText('核心结论：证据有限。').tagName).toBe('STRONG');
  expect(view.getByText(/数据覆盖不足 · 券商研报/)).toBeTruthy();
});

it('勘误在页首和相关章节可见，不改动存档原文', async () => {
  const original = '## 四、板块与主题轮动\n\n原文为**-0.04%**仅用于对照。';
  mocked.getLatest.mockResolvedValue({ data: { ...REPORT, content_md: original,
    data_snapshot_json: { sector_erratum: {
      notice: '样本平均应为 −4.30%。', trade_date: '2026-12-25', corrected_at: '2026-12-26',
    } } } } as never);
  const view = renderWithProviders(<Digest />);
  expect(await view.findByText('样本平均应为 −4.30%。')).toBeTruthy();
  expect(view.getByText(/本节保留原稿/)).toBeTruthy();
  expect(view.getByText('-0.04%').tagName).toBe('STRONG');
});

it('同期线索标明关联依据，保持文章日期和章节', async () => {
  mocked.getLatest.mockResolvedValue({data:REPORT} as never);
  mocked.getReading.mockResolvedValueOnce({data:{id:REPORT.id,report_date:REPORT.report_date,
    sections:[{news:[{id:321,title:'当期公开资料',source:'cls',topics:['逆回购'],cited:false,
      published_at:'2026-08-01T21:00:00Z'}],codes:[],unavailable:0}]}} as never);
  const view = renderWithProviders(<Digest />);
  const links = await view.findAllByText(/当期公开资料/);
  expect(links[0].closest('a')?.getAttribute('href')).toBe('/news/321');
  expect(links[0].closest('section')?.id).toBe('digest-sec-0');
  expect(view.getAllByText('同期线索 · 逆回购').length).toBeGreaterThan(0);
});

it('延伸阅读失败不影响阅读正文', async () => {
  mocked.getLatest.mockResolvedValue({data:REPORT} as never);
  mocked.getReading.mockRejectedValueOnce(new Error('offline'));
  const view = renderWithProviders(<Digest />);
  expect(await view.findByText(/延伸阅读暂未加载/)).toBeTruthy();
  expect(view.getByText('美股三大指数齐涨。')).toBeTruthy();
});

it('distinguishes older UTC writing inputs from the new Beijing-time sample without rewriting articles', () => {
  const archive = { ...REPORT, data_snapshot_json: { edition: 'm3_daily', package_rows: { news: 60 } } };
  const view = render(<Coverage report={archive} />);
  expect(view.getByText(/旧版撰稿材料中的发布时间使用 UTC/)).toBeVisible();
  view.rerender(<Coverage report={{ ...archive, data_snapshot_json: {
    ...archive.data_snapshot_json, news_sample: { timezone: 'Asia/Shanghai', high: 40, supplement: 20 },
  } }} />);
  expect(view.queryByText(/旧版撰稿材料/)).toBeNull();
  expect(view.getByText(/资讯样本 60 条 · 重要度 ≥ 4 共 40 条，3 级补充 20 条/)).toBeVisible();
  view.rerender(<Coverage report={{ ...archive, data_snapshot_json: {
    edition: 'public_data_review', package_rows: {news: 60},
  } }} />);
  expect(view.queryByText(/旧版撰稿材料/)).toBeNull();
});

it('places an unresolved summary concern before the draft and identifies a held revision', async () => {
  const report: DigestReport = { ...REPORT, data_snapshot_json:{
    correction:{status:'held',items:['summary'],glm_used:true},
    review:{status:'held',checks:[{key:'summary',status:'pass',finding:'原始判断',reason:'初步核实',quote:'价格'}],
      third:{status:'held',model:'kimi-k3.1-pro',checks:[{key:'summary',status:'unknown',quote:'若利率上行',reason:'假设写成事实'}]}}
  }, summary_md:'测试摘要内容'};
  mocked.getLatest.mockResolvedValue({data:report} as never);
  const v=renderWithProviders(<Digest/>);
  expect(await v.findByText(/修订稿未通过复核/)).toHaveTextContent('智谱参与校对');
  const issue=document.querySelector('.digest-hero .radar-verdict');
  expect(issue).toHaveTextContent('假设写成事实');
  expect(issue?.nextElementSibling).toHaveTextContent('测试摘要内容');
});

it('同日目录在按日请求尚未返回时保留正文和焦点，仅去除完全重复的开头标题', async () => {
  mocked.getLatest.mockResolvedValue({ data: { ...REPORT,
    content_md: '## 全球市场\n\n**全球市场**\n\n首段仍在。\n\n## 资金流\n\n**资金流变化**\n\n观察第二段。',
  }} as never);
  mocked.getByDate.mockImplementationOnce(() => new Promise(() => {}));
  const view = renderWithProviders(<Digest />);
  await view.findByText('首段仍在。');
  expect(view.container.querySelector('.digest-body')?.textContent?.match(/全球市场/g)).toHaveLength(1);
  expect(view.getByText('资金流变化')).toBeVisible();
  const target = view.container.querySelector('#digest-sec-1');
  fireEvent.click(view.container.querySelectorAll('.digest-toc--desktop a')[1]);
  await waitFor(() => expect(mocked.getByDate).toHaveBeenCalledWith(REPORT.report_date));
  await waitFor(() => expect(document.activeElement).toBe(target));
  expect(view.getByText('首段仍在。')).toBeVisible();
});

it('切换到其他日期时不会继续显示上期正文', async () => {
  mocked.getLatest.mockResolvedValue({ data: REPORT } as never);
  mocked.getByDate.mockImplementationOnce(() => new Promise(() => {}));
  mocked.getList.mockResolvedValue({data:{items:[{report_date:'2026-08-02'},{report_date:'2026-07-30'}],total:2}} as never);
  const view = renderWithProviders(<Digest />);
  const prev = await view.findByLabelText('上一篇');
  await waitFor(() => expect(prev).toHaveProperty('disabled', false));
  fireEvent.click(prev);
  await waitFor(() => expect(view.queryByText('美股三大指数齐涨。')).toBeNull());
});
