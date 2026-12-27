import type { NewsWorkerStatus } from '@/types/news';

export const reasonLabels: Record<string, string> = {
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

export function translationSummary(row?: NewsWorkerStatus) {
  const window = row?.translation_60m;
  if (!window) return null;
  if (!window.completed) return '无已结束记录';
  const deferrals = [
    window.cooldown ? '冷却 ' + window.cooldown : null,
    window.busy ? '繁忙 ' + window.busy : null,
  ].filter(Boolean).join('、');
  return [
    '已结束 ' + window.completed + ' 轮',
    '写入' + (window.unknown_counts ? '至少 ' : ' ') + window.written + ' 行次',
    window.failed ? '失败 ' + window.failed + ' 轮' +
      (window.rejected ? '（其中 422 拒绝 ' + window.rejected + ' 轮）' : '') : null,
    window.skipped ? '跳过 ' + window.skipped + ' 轮' + (deferrals ? '（' + deferrals + '）' : '') : null,
    window.unknown_counts ? window.unknown_counts + ' 轮缺写入计数' : null,
  ].filter(Boolean).join(' · ');
}

export function workerOutcome(row: NewsWorkerStatus) {
  if (row.name === 'news_translate_multilingual_1m') {
    if (row.last_error === 'BatchRejected') return '翻译请求被拒绝（422）';
    if (row.last_error === 'TrialPaused') return '翻译未完成，缺少具体原因';
    if (row.last_error === 'OutputTruncated') return '译文超过输出上限';
  }
  if (row.last_yahoo) {
    const poll = row.last_yahoo;
    const reason = poll.http_status === 429 ? '限流 429'
      : poll.http_status === 403 ? '拒绝访问 403'
      : poll.http_status ? 'HTTP ' + poll.http_status : null;
    if (!poll.attempted) {
      if (poll.state_error) return '冷却状态不可用 · 本轮未请求';
      return poll.cooldown_seconds
        ? [reason, '冷却中', '本轮未请求'].filter(Boolean).join(' · ')
        : '本轮无待查标的';
    }
    const fallback = poll.fallback_missing ? '未配置备用源'
      : poll.fallback_errors ? '备用源异常'
      : poll.fallback_attempted ? '备用源取回 ' + poll.fallback_articles + ' 条' : null;
    return [
      reason ?? ('已查 ' + poll.attempted + ' 个标的'),
      !reason && poll.errors ? '异常 ' + poll.errors : null,
      fallback,
      poll.state_error ? '冷却未保存' : null,
      poll.rejected_items ? '过滤无效条目 ' + poll.rejected_items + ' 条' : null,
      poll.deferred ? '暂缓 ' + poll.deferred + ' 个标的' : null,
      row.last_fetched != null && (!poll.errors || row.last_fetched) ? '候选 ' + row.last_fetched + ' 条' : null,
      row.last_records != null && row.last_status !== 'failed' ? '写入 ' + row.last_records + ' 条' : null,
    ].filter(Boolean).join(' · ');
  }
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
