import ReadingQuality from './ReadingQuality';
import PressRegister from './PressRegister';
import { Link } from 'react-router-dom';
import { evidenceReason } from '@/utils/newsEvidence';
import { reasonLabels, translationSummary, workerOutcome } from './workerOutcome';
import './styles.css';
import { Alert, Badge, Button, Checkbox, Input, List, Spin, Statistic, Table, Tooltip } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { useEffect, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { newsApi } from '@/api/news';
import type { NewsHealthResponse, NewsSourceHealth, NewsWorkerStatus } from '@/types/news';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import FilterToolbar from '@/components/FilterToolbar';
import Panel from '@/components/Panel';
import { useAuthStore } from '@/stores/auth';
import DataFreshnessHint, { QueryStatusAlert, readableData } from '@/components/DataFreshnessHint';
import StatCard from '@/components/StatCard';
import ThemeTag, { type ThemeTagVariant } from '@/components/ThemeTag';
import EmptyState from '@/components/EmptyState';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { formatDateTime, toLocal } from '@/utils/datetime';

const REFRESH_MS = 30_000;
const NO_SOURCES: NewsSourceHealth[] = [];
const NO_WORKERS: NewsWorkerStatus[] = [];

type HealthTone = 'green' | 'yellow' | 'red' | 'unknown' | 'quiet';

const alternatives: Record<string, string[]> = {
  coindesk: ['cointelegraph', 'decrypt'],
  wallstreetcn: ['cls', 'sina_finance'],
  xueqiu: ['cls', 'sina_finance'],
};
const names: Record<string, string> = {
  cointelegraph: 'Cointelegraph', decrypt: 'Decrypt', cls: '财联社', sina_finance: '新浪财经',
};
const interruptions = new Set([
  'http_403_cooldown', 'connection_cooldown', 'missing_credentials',
  'invalid_credentials', 'auth_unavailable',
]);

function statusColor(row: NewsSourceHealth, schedulerRunning?: boolean, reason?: string): HealthTone {
  if (schedulerRunning == null || row.last_24h == null) return 'unknown';
  const status = row.latest_etl?.status?.toLowerCase();
  if (!schedulerRunning || status === 'failed' || interruptions.has(reason ?? '')) return 'red';
  if (!row.last_24h) return 'quiet';
  if (status === 'partial' || status === 'skipped' || row.last_24h < 5) return 'yellow';
  return 'green';
}

const STATUS_LABEL: Record<HealthTone, string> = {
  green: '有更新',
  yellow: '需关注',
  quiet: '暂无新增',
  red: '异常',
  unknown: '未知',
};

/** HealthTone → ThemeTag variant (green/yellow/red → success/warning/error). */
const TONE_VARIANT: Record<HealthTone, ThemeTagVariant> = {
  green: 'success',
  yellow: 'warning',
  red: 'error',
  unknown: 'neutral',
  quiet: 'neutral',
};

/**
 * "x 分钟后 / x 小时后 / x 天后" countdown for a scheduler job's next
 * run time. Past timestamps (clock skew / paused job) read as 已过期.
 */
function formatCountdown(iso: string | null): string {
  if (!iso) return '—';
  const t = toLocal(iso);
  if (!t.isValid()) return '—';
  const diffMin = Math.round((t.valueOf() - Date.now()) / 60000);
  if (diffMin < 0) return '已过期';
  if (diffMin < 1) return '即将运行';
  if (diffMin < 60) return `${diffMin} 分钟后`;
  const h = Math.floor(diffMin / 60);
  if (h < 24) return `${h} 小时后`;
  return `${Math.floor(h / 24)} 天后`;
}

function fmtTime(iso: string | null): string {
  if (!iso) return '—';
  return formatDateTime(iso, 'YYYY-MM-DD HH:mm:ss', '—');
}

function ageMinutes(iso: string | null): number | null {
  if (!iso) return null;
  const ts = toLocal(iso).valueOf();
  if (!Number.isFinite(ts) || ts <= 0 || ts > Date.now()) return null;
  return Math.floor((Date.now() - ts) / 60000);
}

function ageTone(minutes: number | null): string {
  if (minutes === null) return 'var(--text-secondary)';
  if (minutes <= 60) return 'var(--text-secondary)';
  if (minutes <= 6 * 60) return 'var(--color-warning)';
  return 'var(--color-error)';
}

function workerStatusProps(status: string): { variant: ThemeTagVariant; label: string } {
  const s = status?.toLowerCase();
  if (s === 'success') return { variant: 'success', label: '正常' };
  if (s === 'running') return { variant: 'neutral', label: '执行中' };
  if (s === 'partial') return { variant: 'warning', label: '部分完成' };
  if (s === 'skipped') return { variant: 'neutral', label: '已跳过' };
  if (s === 'failed') return { variant: 'error', label: '失败' };
  if (s === 'never_run') return { variant: 'neutral', label: '无同名记录' };
  return { variant: 'warning', label: status || '未知' };
}

type ReviewRows = NonNullable<NonNullable<NewsHealthResponse['reading_review']>['backlog']>;

function ReadingBacklog({rows}: {rows: ReviewRows}) {
  const [more, setMore] = useState(false);
  const limit = 3;
  return <section className="health-backlog" aria-label="正文待办">
    <h3>正文待办 · 抽样发现，非全量</h3>
    {!rows.length ? <p>本次抽样暂无待办。</p> : <>
      <ul id="body-review-list">
        {(more ? rows : rows.slice(0, limit)).map(row =>
          <li key={(row.sample_id == null ? 'feed/' : 'story/') + row.source + '/' + row.reason}>
            <div>
              <strong>{row.source}</strong> · {row.sample_id ? `最近抽样 ${row.count} 条` : "渠道异常"}
              <small>{evidenceReason(row.reason)} · {row.reason}</small>
            </div>
            <div>
              {row.action}
              <small>首次发现 {formatDateTime(row.first_seen)} · 最近 {formatDateTime(row.last_seen)}（北京时间）</small>
            </div>
            {row.sample_id != null && Number.isSafeInteger(row.sample_id) && row.sample_id > 0 &&
              <Link to={'/news/' + row.sample_id} state={{fromList:'/news/health'}}
                aria-label={'查看 ' + row.source + ' 样本 ' + row.sample_id}>查看样本 →</Link>}
          </li>)}
      </ul>
      {rows.length > limit && <Button type="link" aria-expanded={more} aria-controls="body-review-list"
        onClick={() => setMore(!more)}>{more ? '收起待办' : '展开其余 ' + (rows.length-limit) + ' 组'}</Button>}
    </>}
  </section>;
}

export default function NewsHealth() {
  const isAdmin = useAuthStore(s => s.user?.role === 'admin');
  const health = useQuery<NewsHealthResponse>({
    queryKey: ['news-health', isAdmin],
    queryFn: () => newsApi.health().then((r) => r.data),
    refetchInterval: REFRESH_MS,
  });
  const { isLoading, refetch, isRefetching, dataUpdatedAt } = health;
  const data = readableData(health);
  const isMobile = useIsMobile();

  const review = data?.reading_review;
  const schedulerRunning = data?.scheduler_running;
  const jobs = data?.scheduler_jobs ?? [];
  const sources = data?.sources ?? NO_SOURCES;
  const workers = data?.workers ?? NO_WORKERS;
  function reasonFor(row: NewsSourceHealth) {
    if (!isAdmin || !row.job_id || row.latest_etl?.status !== 'skipped') return;
    const job = workers.find(w => w.name === row.job_id);
    if (job?.last_status === 'skipped') return job.last_reason ?? undefined;
  }
  function sourceContext(row: NewsSourceHealth) {
    const reason = reasonFor(row);
    const label = reason && Object.prototype.hasOwnProperty.call(reasonLabels, reason) ? reasonLabels[reason] : null;
    if (row.last_24h !== 0 && !label) return null;
    const related = (alternatives[row.source] ?? []).filter(key =>
      sources.some(s => s.source === key && s.last_24h > 0 && s.latest_etl?.status !== 'failed')
    );
    return (
      <div className="ad-text-xs ad-text-secondary">
        {label && <div>{label}</div>}
        {related.length > 0 && <div>同主题 · 24h 有入库
          {related.map(key => <Link key={key} className="ad-ml-2" to={'/news?source=' + key}>{names[key]}</Link>)}
        </div>}
        {row.source === 'cninfo' && <Link to="/cninfo-reports">另查 A 股定期报告</Link>}
      </div>
    );
  }
  const [workerQuery, setWorkerQuery] = useState('');
  const [needsAttention, setNeedsAttention] = useState(false);
  const translation = workers.find(row => row.translation_60m);
  const summary = translationSummary(translation);
  const keyword = workerQuery.trim().toLowerCase();
  const translationSelected = keyword === translation?.label.toLowerCase();
  const visibleWorkers = workers.filter(row =>
    (!needsAttention || ['failed', 'partial', 'unknown', 'never_run'].includes(row.last_status)
      || (row.last_status === 'skipped' && (interruptions.has(row.last_reason ?? '') || row.last_yahoo?.cooldown_seconds || row.last_yahoo?.state_error))) &&
    (!keyword || (row.label + ' ' + row.name).toLowerCase().includes(keyword))
  );
  const workerTotal = workers.length;
  const workerHealthy = workers.filter((w) => w.last_status?.toLowerCase() === 'success').length;
  const workerPartial = workers.filter(w => w.last_status === 'partial').length;
  const workerUnhealthy = workers.filter(w => w.last_status?.toLowerCase() === 'failed').length;

  /* Multimodal feedback on polled refresh (Apple: causality cue).
     Track which cells changed so we can briefly highlight them after
     each 30s poll instead of letting values silently swap underneath
     the user. The ref holds the previous render's snapshot keyed by
     source key + column so the comparator stays cheap. */
  const prevSnapshotRef = useRef<Map<string, string>>(new Map());
  const changedSourcesRef = useRef<Set<string>>(new Set());
  useEffect(() => {
    const next = new Map<string, string>();
    const changed = new Set<string>();
    for (const row of sources) {
      const key = row.source;
      const snapshot =
        `${row.total}|${row.last_24h}|${row.last_published_at ?? ''}|${row.last_fetched_at ?? ''}|${row.latest_etl?.status ?? ''}|${row.latest_etl?.records ?? ''}`;
      next.set(key, snapshot);
      const prev = prevSnapshotRef.current.get(key);
      if (prev !== undefined && prev !== snapshot) {
        changed.add(key);
      }
    }
    // New rows that did not exist in the previous snapshot are also
    // surfaced — count as "changed" so the flash draws the eye.
    for (const key of next.keys()) {
      if (!prevSnapshotRef.current.has(key)) changed.add(key);
    }
    changedSourcesRef.current = changed;
    prevSnapshotRef.current = next;
  }, [sources]);
  /** Test helper used by the table cells below to gate the flash class. */
  const isSourceChanged = (source: string): boolean =>
    changedSourcesRef.current.has(source);

  /* Same causality cue for the worker table. */
  const prevWorkerSnapshotRef = useRef<Map<string, string>>(new Map());
  const changedWorkersRef = useRef<Set<string>>(new Set());
  useEffect(() => {
    const next = new Map<string, string>();
    const changed = new Set<string>();
    for (const row of workers) {
      const key = row.name;
      const snapshot = `${row.last_status}|${row.last_run ?? ''}|${row.articles_24h}|${row.last_error ?? ''}`;
      next.set(key, snapshot);
      const prev = prevWorkerSnapshotRef.current.get(key);
      if (prev !== undefined && prev !== snapshot) {
        changed.add(key);
      }
    }
    for (const key of next.keys()) {
      if (!prevWorkerSnapshotRef.current.has(key)) changed.add(key);
    }
    changedWorkersRef.current = changed;
    prevWorkerSnapshotRef.current = next;
  }, [workers]);
  const isWorkerChanged = (name: string): boolean => changedWorkersRef.current.has(name);

  const columns: ColumnsType<NewsSourceHealth> = [
    {
      title: '数据源',
      dataIndex: 'source',
      key: 'source',
      width: 200,
      render: (v: string, row) => (
        <div>
          <div className="ad-font-medium">{v}</div>
          <div className="ad-text-xs ad-text-tertiary">{isAdmin && row.job_id}</div>
          {sourceContext(row)}
        </div>
      ),
    },
    {
      title: '状态',
      key: 'status',
      width: 110,
      render: (_v, row) => {
        const color = statusColor(row, schedulerRunning, reasonFor(row));
        return <ThemeTag variant={TONE_VARIANT[color]}>{STATUS_LABEL[color]}</ThemeTag>;
      },
    },
    {
      title: '总数',
      dataIndex: 'total',
      key: 'total',
      width: 90,
      render: (v: number) => v?.toLocaleString() ?? '—',
    },
    {
      title: '最近 24h',
      dataIndex: 'last_24h',
      key: 'last_24h',
      width: 110,
      render: (v: number) =>
        v == null ? '—' : v > 0 ? (
          <ThemeTag variant="accent">{v.toLocaleString()} 条</ThemeTag>
        ) : (
          <ThemeTag>0</ThemeTag>
        ),
    },
    {
      title: '最新发布',
      dataIndex: 'last_published_at',
      key: 'last_published_at',
      width: 200,
      render: (v: string | null) => {
        const minutes = ageMinutes(v);
        const base = fmtTime(v);
        if (minutes === null) return base;
        return (
          <Tooltip title={base}>
            <span className="news-health-age" style={{ color: ageTone(minutes) }}>
              {base} <span className="ad-text-xs">({minutes}m 前)</span>
            </span>
          </Tooltip>
        );
      },
    },
    {
      title: '最新抓取',
      dataIndex: 'last_fetched_at',
      key: 'last_fetched_at',
      width: 200,
      render: (v: string | null) => fmtTime(v),
    },
    {
      title: '最近 ETL',
      key: 'latest_etl',
      render: (_v, row) => {
        const etl = row.latest_etl;
        if (!etl) return <span className="ad-text-tertiary">暂无记录</span>;
        const variant: ThemeTagVariant =
          etl.status === 'success'
            ? 'success'
            : etl.status === 'failed'
              ? 'error'
              : 'warning';
        return (
          <div>
            <ThemeTag variant={variant}>{etl.status}</ThemeTag>
            <span className="ad-text-xs ad-ml-2">
              {etl.records != null ? `${etl.records} 条` : '-'}
            </span>
            {etl.error_msg && (
              <div className="ad-error-ellipsis" title={etl.error_msg}>
                {etl.error_msg}
              </div>
            )}
          </div>
        );
      },
    },
  ];

  const workerColumns: ColumnsType<NewsWorkerStatus> = [
    {
      title: '采集与处理任务',
      key: 'worker',
      width: '31%',
      render: (_v, row) => (
        <div className="news-health-task">
          <div className="ad-font-medium">
            {row.label} <span className="ad-text-xs ad-text-secondary">{row.schedule}</span>
          </div>
          <div className="ad-text-xs ad-text-tertiary">{row.name}</div>
        </div>
      ),
    },
    {
      title: '最近结果',
      key: 'status',
      render: (_v, row) => {
        const { variant, label } = workerStatusProps(row.last_status);
        const outcome = workerOutcome(row);
        return (
          <div className="news-health-outcome">
            <ThemeTag variant={variant}>{label}</ThemeTag>
            {outcome && <span className="news-health-result" data-status={row.last_status}>{outcome}</span>}
          </div>
        );
      },
    },
    {
      title: '最近运行',
      key: 'last_run',
      width: '22%',
      render: (_v, row) => {
        const minutes = ageMinutes(row.last_run);
        const base = fmtTime(row.last_run);
        if (minutes === null) return <span>{base}</span>;
        return (
          <time dateTime={row.last_run ?? undefined} className="news-health-age" style={{ color: ageTone(minutes) }}>
            {base} <span className="ad-text-xs">({minutes}m 前)</span>
          </time>
        );
      },
    },
    {
      title: '24h 来源收录',
      dataIndex: 'articles_24h',
      key: 'articles_24h',
      align: 'right',
      width: 115,
      render: (v: number, row) => row.source_mapped === false ? '—' : v?.toLocaleString() ?? '—',
    },
  ];

  return (
    <PageShell maxWidth="wide">
      <PageHeader
        eyebrow={isAdmin ? '运维' : '资讯'}
        title="资讯健康度"
        description="按数据源展示最近 24 小时收录量和最新发布时间，每 30 秒刷新。"
        extra={
          <div className="ad-flex ad-items-center ad-gap-3">
            {/* 更新时间只留 DataFreshnessHint 一份——原先旁边的
                ad-timestamp「更新于 HH:MM:SS」与它同源重复，已移除。 */}
            <DataFreshnessHint at={data ? dataUpdatedAt : undefined} prefix="上次刷新" />
            <Button size="small" onClick={() => refetch()} loading={isRefetching}>
              立即刷新
            </Button>
          </div>
        }
      />

      <QueryStatusAlert label="资讯健康度" query={health} />
      {isLoading && <Spin />}
      {data && (
        <>
          <p className="ad-text-small">统计截至 {data.as_of ? formatDateTime(data.as_of) : '—'}</p>
          {isAdmin && <>
      <FilterToolbar
        extra={
          <div className="ad-flex ad-items-center ad-gap-2">
            <Badge
              status={schedulerRunning == null ? 'default' : schedulerRunning ? 'success' : 'error'}
              text={
                <span className="ad-font-medium">
                  {schedulerRunning == null ? '调度状态未知' : schedulerRunning ? 'APScheduler 运行中' : 'APScheduler 未运行'}
                </span>
              }
            />
            <span className="ad-timestamp">
              共注册 {data.scheduler_total_jobs ?? '—'} 个任务，其中 news_* {data.scheduler_jobs?.length ?? '—'} 个
            </span>
          </div>
        }
      />

      <div className="ad-flex ad-flex-wrap ad-gap-4 ad-mb-4">
        <div className="news-health-stat">
          <StatCard title="任务总数" value={data.workers ? workerTotal : '—'} loading={isLoading} />
        </div>
        <div className="news-health-stat">
          <StatCard title="正常" value={data.workers ? workerHealthy : '—'} loading={isLoading} />
        </div>
        <div className="news-health-stat">
          <StatCard title="部分完成" value={data.workers ? workerPartial : '—'} loading={isLoading} />
        </div>
        <div className="news-health-stat">
          <StatCard
            title="运行失败"
            value={
              <span
                style={
                  workerUnhealthy > 0 ? { color: 'var(--color-error)' } : undefined
                }
              >
                {data.workers ? workerUnhealthy : '—'}
              </span>
            }
            loading={isLoading}
          />
        </div>
      </div>

      {isAdmin && !!workers.length && <div className="ad-mb-4">
        <Button size="small" onClick={() => document.getElementById('health-workers')?.focus()}>
          查看采集任务与异常 ↓
        </Button>
      </div>}
      <details className="news-health-schedule ad-mb-4">
        <summary>资讯调度时间表 · {jobs.length} 项</summary>
        {jobs.length > 0 ? (
          <div className="news-health-jobs">
            {jobs.map((j) => (
              <div key={j.id} className="news-health-jobs__row">
                <span className="ad-text-small">{j.name}</span>
                <Tooltip
                  title={
                    j.next_run_time
                      ? `下次运行 ${formatDateTime(j.next_run_time)}`
                      : undefined
                  }
                >
                  <span className="ad-text-xs ad-text-tertiary">
                    {formatCountdown(j.next_run_time)}
                  </span>
                </Tooltip>
              </div>
            ))}
          </div>
        ) : (
          <span className="ad-text-tertiary">{data.scheduler_jobs ? '暂无 news_* 任务' : '任务列表未知'}</span>
        )}
      </details>

      {isAdmin && <PressRegister />}
      {isAdmin && review && <Panel title="正文验收与历史复核" padding="md" className="ad-mb-4">
        <p>最近抽查 {review.sample} 条 · 北京时间 {review.at?.slice(0,19).replace('T',' ')} · 历史累计扫描 {review.scanned} 条</p>
        <ReadingQuality review={review}/>
        {review.batch != null && <p>历史本轮扫描 {review.batch} 条 · 缺少有效验收凭据 {review.archive_counts?.unverified ?? 0} 条
          {review.exhausted && ' · 已到本段末尾，后续检查新增记录'}</p>}
        <p>混合样本按内容形态统计（含待核） · 网页正文 {review.counts.page ?? 0} · 来源长文 {review.counts.source_text ?? 0} · 短文本 {review.counts.flash ?? 0} · 单句快讯 {review.counts.wire_line ?? 0} ·
          付费或会员预告 {(review.counts.paid_wall ?? 0)+(review.counts.vip_preview ?? 0)} ·
          声明或访问提示 {(review.counts.notice_only ?? 0)+(review.counts.access_notice ?? 0)}</p>
        <p>本轮新增隔离 {review.held} 条，涉及既有加工或论坛引用的待复核记录 {review.affected} 条。样本含近期、历史及公开讨论引用，各轮可能重叠。</p>
        {review.backlog && <ReadingBacklog rows={review.backlog}/>}
        {review.last_suggestion && <p>最近模型建议 · {review.last_suggestion.at.slice(0,10)} · {review.last_suggestion.source} · {review.last_suggestion.hint}，待人工确认。</p>}
      </Panel>}

      {/* AI cleanup observability (M22-3, 2026-07-05).
          Surfaces the silent-degradation case in ContentFetcher:
          rows that Jina fetched but the LLM refused to clean.
          The four-statistics strip mirrors the
          /api/v1/news/health `ai_cleanup_24h` block. */}
      <Panel title="AI 清理 (近 24h)" padding="md" className="ad-mb-4">
        {data?.ai_cleanup_24h ? (
          <>
            {data.ai_cleanup_24h.alert && (
              <Alert
                className="ad-mb-3"
                type="error"
                showIcon
                message="AI 清理失败率过高"
                description={
                  <>
                    近 24h 共有{' '}
                    <strong>
                      {data.ai_cleanup_24h.cleaned_pct?.toFixed(1) ?? '—'}%
                    </strong>{' '}
                    的抓取被 AI 成功清理（阈值{' '}
                    {data.ai_cleanup_24h.alert_threshold_pct?.toFixed(1) ?? '—'}%）。
                    请核对清理任务的错误记录。
                  </>
                }
              />
            )}
            <div className="ad-flex ad-flex-wrap ad-gap-4 news-health__ai-stats">
              <Statistic
                title="已清理"
                value={data.ai_cleanup_24h.cleaned ?? '—'}
                suffix="条"
                valueStyle={{ color: 'var(--color-success)' }}
              />
              <Statistic
                title="跳过"
                value={data.ai_cleanup_24h.skipped ?? '—'}
                suffix="条"
                valueStyle={{ color: 'var(--text-secondary)' }}
              />
              <Statistic
                title="失败"
                value={data.ai_cleanup_24h.failed ?? '—'}
                suffix="条"
                valueStyle={{
                  color:
                    data.ai_cleanup_24h.failed > 0
                      ? 'var(--color-error)'
                      : 'var(--text-secondary)',
                }}
              />
              <Statistic
                title="清理成功率"
                value={data.ai_cleanup_24h.cleaned_pct ?? '—'}
                precision={1}
                suffix="%"
                valueStyle={{
                  color: data.ai_cleanup_24h.alert
                    ? 'var(--color-error)'
                    : 'var(--color-success)',
                }}
              />
            </div>
          </>
        ) : (
          <span className="ad-text-tertiary">未提供 AI 清理统计</span>
        )}
      </Panel>

          </>}
        <Panel title="数据源健康度" padding="md" className="ad-mb-4">
          {!data.sources ? <span>数据源覆盖情况未知</span> : isMobile ? (
            /* 移动端行式降级（2026-08-03 移动端审计）：7 列宽表 → 行卡片，
               只保留 源名 + 状态 + 24h 条数 + 最近发布 四个关键信息 */
            <List
              className="ad-list-compact mobile-list"
              dataSource={sources}
              renderItem={(row) => {
                const color = statusColor(row, schedulerRunning, reasonFor(row));
                const minutes = ageMinutes(row.last_published_at);
                return (
                  <div
                    key={row.source}
                    className={`mobile-list-item mobile-list-item--static${
                      color === 'red' ? ' news-health-row-red' : ''
                    }${isSourceChanged(row.source) ? ' news-health-row-changed' : ''}`}
                  >
                    <div className="mobile-list-item__row">
                      <div className="mobile-list-item__main">
                        <span className="mobile-list-item__value">{row.source}</span>
                      </div>
                      <div className="mobile-list-item__metrics">
                        <ThemeTag variant={TONE_VARIANT[color]}>{STATUS_LABEL[color]}</ThemeTag>
                        {row.last_24h == null ? '—' : row.last_24h > 0 ? (
                          <ThemeTag variant="accent">{row.last_24h.toLocaleString()} 条</ThemeTag>
                        ) : (
                          <ThemeTag>0</ThemeTag>
                        )}
                      </div>
                    </div>
                    {sourceContext(row)}
                    <div className="mobile-list-item__tags">
                      <span
                        className="mobile-list-item__meta news-health-age"
                        style={{ color: ageTone(minutes) }}
                      >
                        最近发布 {fmtTime(row.last_published_at)}
                        {minutes !== null && ` (${minutes}m 前)`}
                      </span>
                    </div>
                  </div>
                );
              }}
            />
          ) : (
          <Table
            dataSource={sources}
            columns={isAdmin ? columns : columns.filter(column => column.key !== 'latest_etl')}
            rowKey="source"
            pagination={false}
            size="middle"
            scroll={{ x: 'max-content' }}
            rowClassName={(row) => {
              const classes: string[] = [];
              if (statusColor(row, schedulerRunning, reasonFor(row)) === 'red') classes.push('news-health-row-red');
              if (isSourceChanged(row.source)) classes.push('news-health-row-changed');
              return classes.join(' ');
            }}
          />
          )}
        </Panel>

        {isAdmin && <Panel title="Worker 健康度" padding="md">
          <div className="news-health-filters" id="health-workers" tabIndex={-1}>
            <Input allowClear placeholder="搜索名称或任务 ID" aria-label="搜索采集任务"
              value={workerQuery} onChange={event => setWorkerQuery(event.target.value)} />
            <Checkbox checked={needsAttention} onChange={event => setNeedsAttention(event.target.checked)}>
              仅异常与缺记录
            </Checkbox>
            <span aria-live="polite">{visibleWorkers.length} / {workers.length} 项</span>
          </div>
          {summary && translation && (!keyword || translationSelected) && !needsAttention && (
            <div className="news-health-translation">
              <button type="button" onClick={() => setWorkerQuery(translationSelected ? '' : translation.label)}
                aria-pressed={translationSelected} aria-label="筛选多语翻译任务">
                多语翻译 · 近 60 分钟 {translationSelected ? '×' : '→'}
              </button>
              <span>{summary}</span>
              {translation.translation_60m?.last_write_at && (
                <time dateTime={translation.translation_60m.last_write_at}>
                  最近写入 {formatDateTime(translation.translation_60m.last_write_at, 'HH:mm:ss', '—')}
                </time>
              )}
            </div>
          )}
          {visibleWorkers.length > 0 ? (
            isMobile ? (
              /* 移动端行式降级：6 列宽表 → 行卡片（名称+状态+24h 条数+最近运行） */
              <List
                className="ad-list-compact mobile-list"
                dataSource={visibleWorkers}
                renderItem={(row) => {
                  const { variant, label } = workerStatusProps(row.last_status);
                  const minutes = ageMinutes(row.last_run);
                  return (
                    <div
                      key={row.name}
                      className={`mobile-list-item mobile-list-item--static${
                        isWorkerChanged(row.name) ? ' news-health-row-changed' : ''
                      }`}
                    >
                      <div className="mobile-list-item__row">
                        <div className="mobile-list-item__main">
                          <span className="mobile-list-item__value">{row.label}</span>
                        </div>
                        <div className="mobile-list-item__metrics">
                          <ThemeTag variant={variant}>{label}</ThemeTag>
                          <span className="tabular-nums mobile-list-item__meta">
                            {row.source_mapped === false ? '' : `24h ${row.articles_24h?.toLocaleString() ?? '—'} 条`}
                          </span>
                        </div>
                      </div>
                      <div className="mobile-list-item__tags">
                        <span
                          className="mobile-list-item__meta news-health-age"
                          style={{ color: ageTone(minutes) }}
                        >
                          最近运行 {fmtTime(row.last_run)}
                          {minutes !== null && ` (${minutes}m 前)`}
                        </span>
                      </div>
                      {workerOutcome(row) && <div className="mobile-list-item__meta">{workerOutcome(row)}</div>}
                    </div>
                  );
                }}
              />
            ) : (
            <Table
              dataSource={visibleWorkers}
              columns={workerColumns}
              rowKey="name"
              pagination={false}
              size="middle"
              tableLayout="fixed"
              className="news-health-worker-table"
              rowClassName={(row) =>
                isWorkerChanged(row.name) ? 'news-health-row-changed' : ''
              }
            />
            )
          ) : (
            <EmptyState
              title={workers.length ? '没有符合筛选条件的任务' : data.workers ? '暂无任务记录' : '任务数据未知'}
            />
          )}
        </Panel>}
        </>
      )}
    </PageShell>
  );
}
