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
    ...(meta?.coverage_gaps ?? []).map(key => sources[key]),
    ...Object.entries(meta?.package_rows ?? {}).filter(([,count]) => count === 0).map(([key]) => sources[key]),
  ].filter(Boolean));
  const snapshot = meta?.snapshot_at && formatDateTime(meta.snapshot_at.replace(' ', 'T'), 'YYYY-MM-DD HH:mm', '');
  const automated = meta?.edition === 'm3_daily';
  const sample = meta?.news_sample;
  const legacyNewsClock = automated && !sample && (meta?.package_rows?.news ?? 0) > 0;
  const windowEnd = automated && meta.window_end && formatDateTime(meta.window_end, 'YYYY-MM-DD HH:mm', '');
  const dataOnly = meta?.edition === 'public_data_brief';
  const manual = meta?.edition === 'public_data_review';
  if (!meta?.sector_erratum && report.status !== 'partial' && !automated && !manual && !dataOnly && !gaps.size && !failed.length) return null;
  return <div className="digest-coverage" aria-label="研报覆盖说明" role="note">
    {meta?.sector_erratum?.notice && (
      <div className="digest-correction">
        <strong>板块回报勘误 · {meta.sector_erratum.trade_date} 数据</strong>
        <div>{meta.sector_erratum.notice}</div>
      </div>
    )}
    {dataOnly ? <strong>公开数据版 · 自动分析未开放，仅展示有日期和来源的资料</strong> : failed.length > 0 ? <strong>{failed.length === sections.length
      ? `全部 ${failed.length} 节生成失败，暂无有效正文`
      : `${failed.length} 节生成失败 · ${failed.map(s => s.title).join('、')}`}</strong> :
      complete ? <strong>{sections.length} 节正文齐全</strong> : null}
    {meta?.correction && <span className="digest-edit-note">
      {meta.correction.status === 'adopted'
        ? '已采用修订稿 · 修订后通过三轮复核'
        : meta.correction.status === 'held' ? '修订稿未通过复核 · 保留原稿' : '修订未完成 · 保留原稿'}
      {meta.correction.glm_used && ' · 智谱参与校对'}
    </span>}
    {gaps.size > 0 && <span>数据覆盖不足 · {[...gaps].join('、')}</span>}
    {manual && <span>公开数据补充版 · 未使用自动模型撰稿</span>}
    {automated && <span>{meta.repaired ? '当日补生成 · 原失败记录已保留' : '自动生成'} · 仅用公开资料</span>}
    {automated && (meta.delivery_gate === 'blocked' || (!meta.delivery_gate &&
      (gaps.size > 0 || meta.review?.status === 'pending' || meta.review?.status === 'held'))) &&
      <span>未满足邮件投递条件</span>}
    {automated && meta.delivery_gate === 'disabled' && <span>生成时未启用邮件投递</span>}
    {automated && meta.delivery_gate === 'eligible' && <span>符合邮件投递条件 · 不代表已送达</span>}
    {windowEnd && <span>资讯截至北京时间 {windowEnd}</span>}
    {sample?.timezone === 'Asia/Shanghai' && (
      <span>资讯样本 {sample.high + sample.supplement} 条 · 重要度 ≥ 4 共 {sample.high} 条，3 级补充 {sample.supplement} 条 · 按北京时间发布</span>
    )}
    {legacyNewsClock && <div className="digest-correction">
      <strong>历史时点提示</strong>
      <div>本期资讯按北京时间划定窗口，旧版撰稿材料中的发布时间使用 UTC。跨日判断请以资讯详情的北京时间为准。</div>
    </div>}
    {snapshot && <span>{dataOnly || automated ? '采集于北京时间' : '数据截至北京时间'} {snapshot}</span>}
    {report.status === 'partial' && !dataOnly && !manual && !failed.length && !gaps.size && (!meta?.review || meta.review.status === 'passed') &&
      <span>{automated ? '正文篇幅或章节格式未达标。' : '报告未通过全部完整性检查，具体原因未记录。'}</span>}
  </div>;
}

// Keys mirror SectionSpec.facts_keys. Packets describe available inputs, never proof of citation.
const inputs: Record<string, string[]> = {
  overnight_news: ['news'],
  macro_policy: ['macro', 'news'],
  market_recap: ['scores', 'fund_flow', 'news'],
  sector_rotation: ['sector', 'fund_flow'],
  watchlist_lens: ['watchlist', 'sentiment', 'news'],
  outlook_risks: ['sellside', 'news', 'sector'],
};

export function SectionMaterials({report, title}: {report: DigestReport; title: string}) {
  const meta = report.data_snapshot_json;
  const matches = report.sections_json?.filter(s => s.title === title) ?? [];
  const section = matches.length === 1 ? matches[0] : undefined;
  const keys = section && Object.prototype.hasOwnProperty.call(inputs, section.key) ? inputs[section.key] : undefined;
  if (!keys || meta?.edition !== 'm3_daily' || (meta.report_date && meta.report_date !== report.report_date)) {
    return <p className="digest-materials">本节未能匹配资料快照，请核对原文日期和出处。</p>;
  }
  const missing = new Set([...(meta.coverage_gaps ?? []), ...(Array.isArray(meta.degraded) ? meta.degraded : [])]);
  const time = (s?:string) => s && formatDateTime(s.replace(' ', 'T'), 'MM-DD HH:mm', '');
  const snapshot = time(meta.snapshot_at);
  const end = time(meta.window_end);
  return <div className="digest-materials">
    <span>{snapshot ? '采集 '+snapshot : '采集时间未知'}{keys.includes('news') && (end ? ' · 资讯截至 '+end : ' · 资讯截止时间未知')}（北京时间）</span>
    <span>本节资料 · {keys.map((key,i) => {
      const n = meta.package_rows?.[key];
      const gap = missing.has(key) || (key === 'news' && missing.has('rated_news'));
      const status = n === 0 ? '无样本' : gap ? '覆盖不足' : n == null ? '覆盖未知' : '';
      return <span key={key}>{i > 0 && '、'}{sources[key]}{status && <strong>（{status}）</strong>}</span>;
    })}</span>
  </div>;
}
