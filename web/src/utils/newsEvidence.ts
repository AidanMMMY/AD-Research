import type { NewsArticle } from '@/types/news';

// Status comes from the server. A compact response may omit every text field.
export function leadOnly(item: NewsArticle): boolean {
  return item.evidence_status === 'lead_only' || !!item.link_only;
}

const reasons = new Map(Object.entries({
  unverified_time: '发稿时间或订阅时效待核',
  ai_restricted: '来源限制分析使用',
  link_only: '仅提供原文链接',
  title_only: '仅有标题',
  title_echo: '正文重复标题',
  excerpt_only: '仅有摘录',
  feed_only: '仅有来源简介',
  truncated: '正文疑似截断',
  storage_clipped: '收录文本可能被截断',
  duplicate: '近似转载，不能重复计证',
  shorter_teaser: '仅取得部分内容',
  access_uncertain: '原站访问范围待核',
  origin_denied: '原站限制访问',
  origin_empty: '原站返回空内容',
  origin_http_error: '原站响应异常',
  origin_network: '原站连接失败',
  thin_or_junk: '提取文本过短或含杂项',
  empty_extraction: '未提取到正文',
  fetch_failed: '正文提取失败',
  paid_wall: '原站要求付费',
  vip_preview: '会员内容预告',
  notice_only: '仅有声明',
  access_notice: '仅有访问提示',
  forum_template: '仅有页面模板',
  unverified: '正文完整性待核',
  stale_analysis: '旧分析待复核',
}));

export function evidenceReason(code?: string | null): string {
  return reasons.get(code ?? '') ?? '资料待核';
}

export function leadReason(item: NewsArticle): string {
  return evidenceReason(item.link_only ? 'link_only' : item.evidence_reason ?? item.content_quality);
}
