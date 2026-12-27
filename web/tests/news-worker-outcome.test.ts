import { expect, it } from 'vitest';
import { translationSummary, workerOutcome } from '@/pages/NewsHealth/workerOutcome';
import type { NewsWorkerStatus } from '@/types/news';

const base: NewsWorkerStatus = {
  name: 'news_global_rss_b_60m', label: 'RSS B', schedule: '每小时',
  last_status: 'partial', last_fetched: 12, last_records: 2, articles_24h: 0,
  last_run: null, last_error: null, last_reason: 'feed_errors',
};

it('preserves output alongside mixed failures and cooldowns', () => {
  expect(workerOutcome({ ...base, last_feeds: {attempted: 11, errors: 2, deferred: 1} }))
    .toBe('轮询 11 源 · 异常 2 · 冷却 1 · 候选 12 · 写入 2');
});

it('distinguishes no work due from an empty poll and keeps legacy outcomes', () => {
  expect(workerOutcome({ ...base, last_feeds: {attempted: 0, errors: 0, deferred: 0} }))
    .toBe('本轮暂无到期来源');
  expect(workerOutcome({ ...base, last_reason: 'no_articles' })).toBe('本次未取回文章');
});

const yahoo: NewsWorkerStatus = {
  ...base, name: 'news_yahoo_5m', last_reason: null, last_status: 'failed',
  last_fetched: 0, last_records: 0, last_error: 'HTTP 429',
  last_yahoo: {
    attempted: 1, errors: 1, deferred: 16, http_status: 429, cooldown_seconds: 3600,
    fallback_missing: 1, fallback_articles: 0, fallback_attempted: 0, fallback_errors: 0,
    rejected_items: 0, state_error: 0,
  },
};

it('reports Yahoo refusal separately from the fallback and from article output', () => {
  expect(workerOutcome(yahoo)).toBe('限流 429 · 未配置备用源 · 暂缓 16 个标的');
  const partial = {
    ...yahoo, last_status: 'partial' as const, last_records: 1,
    last_yahoo: {...yahoo.last_yahoo!, fallback_missing: 0, fallback_attempted: 1, fallback_articles: 2},
  };
  expect(workerOutcome(partial)).toBe('限流 429 · 备用源取回 2 条 · 暂缓 16 个标的 · 写入 1 条');
});

it('keeps an unattempted Yahoo poll distinct from another upstream failure', () => {
  const waiting = {
    ...yahoo, last_status: 'skipped' as const, last_error: null,
    last_yahoo: {...yahoo.last_yahoo!, attempted: 0, errors: 0, deferred: 17, fallback_missing: 0},
  };
  expect(workerOutcome(waiting)).toBe('限流 429 · 冷却中 · 本轮未请求');
  expect(workerOutcome({...waiting, last_yahoo: {...waiting.last_yahoo, state_error: 1}}))
    .toBe('冷却状态不可用 · 本轮未请求');
});

it('describes empty valid output, rejected items and prior records without new telemetry', () => {
  const quiet = {
    ...yahoo, last_status: 'success' as const, last_error: null,
    last_yahoo: {...yahoo.last_yahoo!, errors: 0, deferred: 0, http_status: 0, fallback_missing: 0, cooldown_seconds: 0},
  };
  expect(workerOutcome(quiet)).toBe('已查 1 个标的 · 候选 0 条 · 写入 0 条');
  expect(workerOutcome({...quiet, last_yahoo: {...quiet.last_yahoo, rejected_items: 3, errors: 1}}))
    .toContain('过滤无效条目 3 条');
  expect(workerOutcome({...yahoo, last_yahoo: undefined})).toBe('HTTP 429');
});

it('separates recent write volume from the last translation slot and protects unknown failures', () => {
  const row: NewsWorkerStatus = {
    ...base, name: 'news_translate_multilingual_1m', last_reason: null, last_status: 'failed',
    last_error: 'BatchRejected', translation_60m: {
      completed: 12, failed: 3, rejected: 2, skipped: 5, cooldown: 3, busy: 1,
      written: 9, unknown_counts: 1, last_write_at: null,
    },
  };
  expect(workerOutcome(row)).toContain('422');
  expect(workerOutcome({ ...row, last_error: 'TrialPaused' })).not.toContain('422');
  expect(translationSummary(row)).toContain('至少 9 行次');
  expect(translationSummary(row)).toContain('失败 3 轮（其中 422 拒绝 2 轮）');
  expect(translationSummary(row)).toContain('跳过 5 轮（冷却 3、繁忙 1）');
  expect(translationSummary(base)).toBeNull();
  expect(translationSummary({ ...row, translation_60m: { ...row.translation_60m!, completed: 0 } }))
    .toContain('无已结束记录');
});
