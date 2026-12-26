import { expect, it } from 'vitest';
import { workerOutcome } from '@/pages/NewsHealth/workerOutcome';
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
