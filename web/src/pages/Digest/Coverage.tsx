import type { DigestReport } from '@/api/digest';
import { formatDateTime } from '@/utils/datetime';

const sources: Record<string, string> = {
  macro: '宏观指标', sector: '板块', scores: '综合评分', fund_flow: '资金流向',
  rated_news: '重要度 ≥ 3 的资讯', news: '重要度 ≥ 3 的资讯', watchlist: '公开评分样本',
  sentiment: '公开样本近 3 日情绪', sellside: '券商研报',
};

export default function Coverage({report}: {report: DigestReport}) {
  const meta = report.data_snapshot_json;
  const sections = report.sections_json ?? [];
  const failed = sections.filter(s => s.status === 'failed');
  const complete = sections.length > 0 && sections.every(s => s.status === 'success' && s.chars > 0);
  const degraded = Array.isArray(meta?.degraded) ? meta.degraded : [];
  const gaps = new Set([
    ...degraded.map(key => sources[key]),
    ...Object.entries(meta?.package_rows ?? {}).filter(([,count]) => count === 0).map(([key]) => sources[key]),
  ].filter(Boolean));
  const snapshot = meta?.snapshot_at && formatDateTime(meta.snapshot_at.replace(' ', 'T'), 'YYYY-MM-DD HH:mm', '');
  const dataOnly = meta?.edition === 'public_data_brief';
  const manual = meta?.edition === 'public_data_review';
  if (report.status !== 'partial' && !manual && !dataOnly && !gaps.size && !failed.length) return null;
  return <div className="digest-coverage" aria-label="研报覆盖说明" role="note">
    {dataOnly ? <strong>公开数据版 · 自动分析未开放，仅展示有日期和来源的资料</strong> : failed.length > 0 ? <strong>{failed.length === sections.length
      ? `全部 ${failed.length} 节生成失败，暂无有效正文`
      : `${failed.length} 节生成失败 · ${failed.map(s => s.title).join('、')}`}</strong> :
      complete ? <strong>{sections.length} 节正文齐全</strong> : null}
    {gaps.size > 0 && <span>数据覆盖不足 · {[...gaps].join('、')}</span>}
    {manual && <span>公开数据补充版 · 未使用自动模型撰稿</span>}
    {snapshot && <span>{dataOnly ? '采集于北京时间' : '数据截至北京时间'} {snapshot}</span>}
    {report.status === 'partial' && !dataOnly && !manual && !failed.length && !gaps.size &&
      <span>报告未通过全部完整性检查，具体原因未记录。</span>}
  </div>;
}
