import './DigestSummaryCard.css';

import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { FileTextOutlined, ArrowRightOutlined } from '@ant-design/icons';
import { digestApi, isDigestNotFound, digestRetry, DIGEST_STALE_TIME } from '@/api/digest';
import LoadingBlock from '@/components/LoadingBlock';

/** 把 summary_md 拍平成纯文本（去 markdown 记号），供 3 行摘要展示。 */
export function summaryToPlainText(md: string | null | undefined): string {
  if (!md) return '';
  return md
    .split('\n')
    .map((line) =>
      line
        .replace(/^\s{0,3}#{1,6}\s+/, '') // 标题
        .replace(/^\s*[-*+]\s+/, '') // 无序列表
        .replace(/^\s*\d+[.)、]\s+/, '') // 有序列表
        .replace(/^\s*>\s?/, '') // 引用
        .replace(/[*_`~]/g, '') // 强调/代码记号
        .trim(),
    )
    .filter(Boolean)
    .slice(0, 3)
    .join('；');
}

export default function DigestSummaryCard() {
  // 轻量摘要（staleTime 5min）；useQuery 放在组件内以便测试 mock api 层
  const { data, isPending, error, refetch } = useQuery({
    queryKey: ['digest', 'latest-summary'],
    queryFn: () => digestApi.getLatestSummary().then((r) => r.data),
    staleTime: DIGEST_STALE_TIME,
    retry: digestRetry,
  });

  const notFound = error != null && isDigestNotFound(error);
  const status = data && {
    partial: '部分章节缺失', failed: '生成失败', running: '生成中', pending: '待生成', success: '',
  }[data.status];

  return (
    <section className="desk-panel digest-summary-card" aria-label="每日研报">
      <MorningLandscape />
      <div className="desk-head">
        <h2><FileTextOutlined />每日研报</h2>
        {data && <time dateTime={data.report_date}>{data.report_date}</time>}
        {status && <span className="desk-status">{status}</span>}
      </div>
      {isPending ? <LoadingBlock size="sm" /> : notFound ? (
        <p>暂无研报，计划每日 6:30 生成</p>
      ) : error ? (
        <p>研报摘要加载失败 <button onClick={() => void refetch()}>重试</button></p>
      ) : data ? (
        <Link to={`/digest?date=${data.report_date}`} aria-label={`阅读每日研报全文：${data.title}`}>
          <strong>{data.title}</strong>
          <p>{summaryToPlainText(data.summary_md) || '暂无摘要'}</p>
          <span>查看研报 <ArrowRightOutlined /></span>
        </Link>
      ) : null}
    </section>
  );
}

// Decorative contour lines, independent of the market chart.
function MorningLandscape() {
  return (
    <svg className="digest-scenery" viewBox="0 0 360 200" preserveAspectRatio="xMaxYMax meet" aria-hidden="true">
      <circle cx="258" cy="68" r="30" fill="var(--color-warning-bright)" opacity=".72" />
      <g fill="none" stroke="currentColor" strokeWidth=".8">
        {[41, 53, 65].map(r => <circle key={r} cx="258" cy="68" r={r} opacity=".14" />)}
        <path d="M193 52q4 -3 9 1q2 -6 8 -6 M206 61q3 -2 6 1q3 -4 6 -4" strokeWidth="1.5" />
      </g>
      {[
        'M0 147Q54 137 100 116T163 91Q174 86 185 90T225 81T251 80Q274 90 285 81T323 66T366 54',
        'M0 158C75 139 102 151 160 111S230 140 304 95Q331 74 366 79',
        'M0 174Q60 166 85 151C130 124 171 150 206 128S245 132 281 117S318 94 366 101',
        'M0 182C95 192 119 142 182 151S260 122 301 131T366 116',
        'M0 204C100 164 165 198 221 168S282 178 366 134',
      ].map((path, i) => (
        <g key={path}>
          <path d={path + ' V220H0Z'} fill="var(--desk-paper)" />
          <path d={path + ' V220H0Z'} fill="currentColor" opacity={0.07 + i * 0.12} />
          {Array.from({ length: 11 }, (_, n) => (
            <path key={n} d={path} transform={`translate(0 ${n * 3.5})`} fill="none"
              stroke="currentColor" opacity={0.26 - n * 0.018} strokeWidth=".85" />
          ))}
        </g>
      ))}
    </svg>
  );
}
