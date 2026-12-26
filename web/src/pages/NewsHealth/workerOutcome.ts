import type { NewsWorkerStatus } from '@/types/news';

const reasonLabels: Record<string, string> = {
  no_due_feeds: '本轮暂无到期来源', feed_errors: '订阅源异常', feed_cooldown: '部分来源冷却中',
  lock_busy: '已有任务在执行',
  no_articles: '本次未取回文章', missing_credentials: '未配置访问凭据',
  invalid_credentials: '访问凭据无效', auth_unavailable: '暂时无法验证凭据',
  generation_busy: '等待当前生成任务完成', subscription_cooldown: '订阅接口冷却或暂不可用',
  personal_trial: '个人订阅后台任务未启用', provider_unavailable: '模型暂不可用',
  http_403_cooldown: '上游拒绝访问（403），每 30 分钟复查',
  connection_cooldown: '连接失败，每 30 分钟复查', lock_in_use: '已有任务在执行',
  no_recent_verified_filings: '近期无已核实披露', write_error: '写入异常', symbol_error: '部分标的获取失败',
};

export function workerOutcome(row: NewsWorkerStatus) {
  if (row.last_feeds) {
    const { attempted, errors, deferred } = row.last_feeds;
    if (!attempted && !deferred) return reasonLabels.no_due_feeds;
    return [
      '轮询 ' + attempted + ' 源',
      errors ? '异常 ' + errors : null,
      deferred ? '冷却 ' + deferred : null,
      row.last_fetched != null ? '候选 ' + row.last_fetched : null,
      row.last_records != null ? '写入 ' + row.last_records : null,
    ].filter(Boolean).join(' · ');
  }
  if (row.last_reason && reasonLabels[row.last_reason]) return reasonLabels[row.last_reason];
  if (row.last_error) return row.last_error;
  if (row.last_status === 'success' && row.last_fetched != null && row.last_records != null) {
    return `取回 ${row.last_fetched} 条 · 写入 ${row.last_records} 条`;
  }
  return '';
}
