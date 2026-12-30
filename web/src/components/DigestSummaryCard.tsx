import './DigestSummaryCard.css';
import AlloyOrbit from './AlloyOrbit';

import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { ArrowRightOutlined, CaretRightFilled, PauseOutlined } from '@ant-design/icons';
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

const pauseKey = 'alloy:digest-orbit-paused';

export default function DigestSummaryCard() {
  const [paused, setPaused] = useState(() => {
    try { return sessionStorage.getItem(pauseKey) === '1'; }
    catch { return false; }
  });
  const toggle = () => {
    setPaused(!paused);
    try { sessionStorage.setItem(pauseKey, paused ? '0' : '1'); }
    catch { /* Motion controls work without storage. */ }
  };
  const motionLabel = paused ? '继续研报封面动画' : '暂停研报封面动画';
  // 轻量摘要（staleTime 5min）；useQuery 放在组件内以便测试 mock api 层
  const { data, isPending, error, refetch } = useQuery({
    queryKey: ['digest', 'latest-summary'],
    queryFn: () => digestApi.getLatestSummary().then((r) => r.data),
    staleTime: DIGEST_STALE_TIME,
    retry: digestRetry,
  });

  const notFound = error != null && isDigestNotFound(error);
  const status = data && {
    partial: '部分完成', failed: '生成失败', running: '生成中', pending: '待生成', success: '',
  }[data.status];

  return (
    <section className="desk-panel digest-summary-card" aria-label="每日研报" data-orbit-paused={paused}>
      <AlloyOrbit entrance="cover" />
      <div className="desk-head">
        <h2>每日研报</h2>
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
      <button type="button" className="cover-motion" aria-label={motionLabel} title={motionLabel}
        onClick={toggle}>
        {paused ? <CaretRightFilled aria-hidden /> : <PauseOutlined aria-hidden />}
      </button>
    </section>
  );
}
