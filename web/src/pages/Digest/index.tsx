import Coverage from './Coverage';
import { useMemo } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import dayjs from 'dayjs';
import { Button, DatePicker } from 'antd';
import { LeftOutlined, RightOutlined, ReadOutlined, UnorderedListOutlined } from '@ant-design/icons';
import './styles.css';
import { digestApi, isDigestNotFound, digestRetry, DIGEST_STALE_TIME } from '@/api/digest';
import type { DigestReport, DigestSectionStatus, DigestStatus } from '@/api/digest';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import AlloyOrbit from '@/components/AlloyOrbit';
import Panel from '@/components/Panel';
import ThemeTag from '@/components/ThemeTag';
import type { ThemeTagVariant } from '@/components/ThemeTag';
import EmptyState from '@/components/EmptyState';
import LoadingBlock from '@/components/LoadingBlock';
import Markdown from '@/components/Markdown';
import { shanghaiDate } from '@/utils/market';
import { formatDateTime } from '@/utils/datetime';

/**
 * 每日夜间 AI 综合研报（B6，2026-08-02）。
 *
 * 设计要点：
 * - 移动优先：核心场景是手机晨读。竖屏字号/行高/留白优先，
 *   桌面端正文轨收敛到 ~720px 居中（PageShell reading 语义在
 *   本页内联实现，因为还需要给目录留侧栏列）。
 * - 目录从 content_md 的 `##` 标题提取锚点；sections_json 仅用于
 *   给对应章节标注失败状态（按 title 匹配，分节只有 success/failed）。
 * - 历史导航：上一篇/下一篇读取实际历史目录，URL ?date= 直达。
 */

// CJK text and punctuation can touch both sides of a strong delimiter.
// Normalize paired inline emphasis only. Preserve the original stored report.
function digestMarkdown(text: string): string {
  return text.replace(/\*\*([^*\n]+)\*\*/gu, (match: string, label: string, offset: number) => {
    const left = text[offset - 1] ?? '';
    const right = text[offset + match.length] ?? '';
    const before = /[\p{L}\p{N}]/u.test(left) && /^[\p{P}\p{S}]/u.test(label);
    const after = /[\p{L}\p{N}]/u.test(right) && /[\p{P}\p{S}]$/u.test(label);
    return (before ? ' ' : '') + match + (after ? ' ' : '');
  });
}

const STATUS_META: Record<DigestStatus, { label: string; variant: ThemeTagVariant }> = {
  pending: { label: '生成中', variant: 'default' },
  running: { label: '生成中', variant: 'accent' },
  success: { label: '完整', variant: 'success' },
  partial: { label: '部分完成', variant: 'warning' },
  failed: { label: '生成失败', variant: 'error' },
};

interface ContentSection {
  title: string;
  body: string;
  anchor: string;
}
/** 把 content_md 按 `## ` 二级标题切成可锚点定位的章节。导出供 vitest 单测。 */
export function splitContent(md: string): { intro: string; sections: ContentSection[] } {
  const lines = md.split('\n');
  const sections: ContentSection[] = [];
  const introLines: string[] = [];
  let current: ContentSection | null = null;

  const flush = () => {
    if (current) {
      current.body = current.body.trim();
      sections.push(current);
    }
  };

  for (const line of lines) {
    const m = /^##\s+(.+?)\s*$/.exec(line);
    if (m) {
      flush();
      current = {
        title: m[1].replace(/#+\s*$/, '').trim(),
        body: '',
        anchor: `digest-sec-${sections.length}`,
      };
    } else if (current) {
      current.body += `${line}\n`;
    } else if (!/^#\s+/.test(line)) {
      // 防御：intro（首个 ## 之前）里残留的一级标题行直接丢弃——
      // 标题由 hero 卡渲染，2026-08-21 前入库的旧数据可能自带 `# 标题`
      // H1（已在服务端清洗，此处双保险），不剥会显示成双标题。
      introLines.push(line);
    }
  }
  flush();

  return { intro: introLines.join('\n').trim(), sections };
}

function todayStr(): string {
  return shanghaiDate();
}

function scrollToAnchor(anchor: string) {
  const el = typeof document !== 'undefined' ? document.getElementById(anchor) : null;
  if (el && typeof el.scrollIntoView === 'function') {
    el.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }
}

interface TocProps {
  sections: ContentSection[];
  report: DigestReport;
}

function TocList({ sections, report }: TocProps) {
  // sections_json 仅作状态角标来源（按 title 匹配），锚点以 content_md 为准。
  // 后端分节状态只有 success/failed；「降级」语义在整篇 status=partial 徽标上。
  const statusByTitle = useMemo(() => {
    const map = new Map<string, DigestSectionStatus>();
    for (const s of report.sections_json ?? []) {
      map.set(s.title, s.status);
    }
    return map;
  }, [report.sections_json]);

  if (sections.length === 0) return null;
  return (
    <ul className="digest-toc__list">
      {sections.map((sec) => {
        const st = statusByTitle.get(sec.title);
        return (
          <li key={sec.anchor}>
            <button
              type="button"
              className="digest-toc__item"
              onClick={() => scrollToAnchor(sec.anchor)}
            >
              <span className="digest-toc__title">{sec.title}</span>
              {st === 'failed' && <span className="digest-toc__dot digest-toc__dot--failed" title="生成失败" />}
            </button>
          </li>
        );
      })}
    </ul>
  );
}

export default function Digest() {
  const [searchParams, setSearchParams] = useSearchParams();
  const dateParam = searchParams.get('date');
  // ?date=YYYY-MM-DD 按日取，否则取最新一篇；useQuery 放组件内便于 mock api 层
  const {
    data: report,
    isPending,
    error,
    refetch,
  } = useQuery({
    queryKey: ['digest', 'report', dateParam ?? 'latest'],
    queryFn: () =>
      (dateParam ? digestApi.getByDate(dateParam) : digestApi.getLatest()).then((r) => r.data),
    staleTime: DIGEST_STALE_TIME,
    retry: digestRetry,
  });

  const allFailed = Boolean(report?.sections_json?.length && report.sections_json.every(s => s.status === 'failed'));
  const { intro, sections } = useMemo(
    () => splitContent(allFailed ? '' : report?.content_md ?? ''),
    [allFailed, report?.content_md],
  );

  const goToDate = (date: string) => setSearchParams({ date });
  const goLatest = () => setSearchParams({});

  const currentDate = dateParam ?? report?.report_date ?? null;
  const archive = useQuery({
    queryKey:['digest','archive',100],
    queryFn: async () => (await digestApi.getList({page:1,page_size:100})).data,
    enabled: !!report, staleTime:DIGEST_STALE_TIME, retry:false,
  });
  const dates = (archive.data?.items ?? []).map(r => r.report_date).sort();
  const previous = dates.filter(d => currentDate && d < currentDate).pop();
  const next = dates.find(d => currentDate && d > currentDate);
  const statusMeta = report ? STATUS_META[report.status] ?? STATUS_META.pending : null;

  return (
    <PageShell maxWidth="wide" className="digest-page">
      <PageHeader
        eyebrow="资讯与研究"
        title="每日研报"
        description="汇总市场、宏观和资讯，计划于每日北京时间 06:30 生成"
        data-onboard="digest"
      />

      {isPending ? (
        <LoadingBlock size="lg" />
      ) : error && isDigestNotFound(error) ? (
        <Panel variant="default">
          <EmptyState
            icon={<ReadOutlined />}
            title="暂无该日研报"
            description="当前日期没有可阅读的报告，请稍后再来"
            action={
              dateParam ? (
                <Button type="primary" onClick={goLatest}>
                  查看最近一篇
                </Button>
              ) : undefined
            }
          />
        </Panel>
      ) : error ? (
        <Panel variant="default">
          <EmptyState
            title="研报加载失败"
            description="请稍后重试"
            action={<Button onClick={() => refetch()}>重试</Button>}
          />
        </Panel>
      ) : report ? (
        <>
          {archive.isError && <p role="status">历史目录读取失败，可按日期查找。<Button size="small" onClick={() => void archive.refetch()}>重试目录</Button></p>}
          {(archive.data?.total ?? 0) > 100 && <p>前后篇导航覆盖最近 100 份，早期资料请按日期查找。</p>}
          {/* 历史导航 */}
          <div className="digest-nav">
            <Button
              size="small"
              icon={<LeftOutlined />}
              disabled={!previous}
              onClick={() => previous && goToDate(previous)}
              aria-label="上一篇"
            >
              上一篇
            </Button>
            <DatePicker size="small" aria-label="研报日期" allowClear={false}
              value={currentDate ? dayjs(currentDate) : null} disabledDate={d => d.format('YYYY-MM-DD') > todayStr()}
              onChange={v => v && goToDate(v.format('YYYY-MM-DD'))}/>
            <Button
              size="small"
              onClick={() => next && goToDate(next)}
              disabled={!next}
              aria-label="下一篇"
            >
              下一篇
              <RightOutlined />
            </Button>
            {dateParam && (
              <Button size="small" type="link" onClick={goLatest}>
                回到最新
              </Button>
            )}
          </div>

          {/* 首屏：标题 + 状态徽章 + 摘要卡 */}
          <Panel variant="default" className="digest-hero">
            <AlloyOrbit />
            <div className="digest-hero__meta">
              {statusMeta && (
                <ThemeTag variant={statusMeta.variant}>{statusMeta.label}</ThemeTag>
              )}
              <span className="digest-hero__date tabular-nums">{report.report_date}</span>
            </div>
            <h2 className="digest-hero__title">{report.title}</h2>
            <Coverage report={report} />
            {!allFailed && report.summary_md && (
              <div className="digest-hero__summary prose-reading">
                <Markdown source={digestMarkdown(report.summary_md)} />
              </div>
            )}
            <div className="digest-hero__foot">
              {!allFailed && report.llm_model && report.data_snapshot_json?.edition !== 'public_data_review' && <span>模型 {report.llm_model}</span>}
              {report.finished_at && (
                <span>更新于 {formatDateTime(report.finished_at, 'YYYY-MM-DD HH:mm', '')}</span>
              )}
            </div>
          </Panel>

          {/* 移动端可折叠目录 */}
          {sections.length > 0 && (
            <details className="digest-toc digest-toc--mobile">
              <summary>
                <UnorderedListOutlined /> 目录（{sections.length} 个章节）
              </summary>
              <TocList sections={sections} report={report} />
            </details>
          )}

          <div className="digest-layout">
            {/* 桌面端粘性侧栏目录 */}
            {sections.length > 0 && (
              <aside className="digest-toc digest-toc--desktop" aria-label="章节目录">
                <div className="digest-toc__heading">目录</div>
                <TocList sections={sections} report={report} />
              </aside>
            )}

            {/* 正文 */}
            <article className="digest-body">
              {intro && (
                <div className="prose-reading digest-body__intro">
                  <Markdown source={digestMarkdown(intro)} />
                </div>
              )}
              {sections.map((sec) => (
                <section key={sec.anchor} id={sec.anchor} className="digest-section">
                  <h2 className="digest-section__title">{sec.title}</h2>
                  {report.data_snapshot_json?.sector_erratum?.notice && /板块|今日关注/.test(sec.title) && (
                    <p className="digest-correction" role="note">
                      本节保留原稿。板块近一个月回报和相对强度的原始单位有误，请以页首勘误为准。
                    </p>
                  )}
                  <div className="prose-reading">
                    <Markdown source={digestMarkdown(sec.body)} />
                  </div>
                </section>
              ))}
              {!allFailed && !intro && sections.length === 0 && (
                <EmptyState title="本篇研报暂无正文" />
              )}
            </article>
          </div>
        </>
      ) : null}
    </PageShell>
  );
}
