import { Alert, Button, Tooltip } from 'antd';
import { useEffect, useState } from 'react';
import type { UseQueryResult } from '@tanstack/react-query';
import { formatDateTimeSeconds, toLocal } from '@/utils/datetime';

interface Props {
  at: string | Date | number | null | undefined;
  prefix?: string;
}

export default function DataFreshnessHint({ at, prefix = '数据时间' }: Props) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 60_000);
    return () => clearInterval(t);
  }, []);

  const ts = typeof at === 'string' ? toLocal(at).valueOf() : at instanceof Date ? at.getTime() : at;
  if (ts == null || ts <= 0 || !Number.isFinite(new Date(ts).getTime())) {
    return <span className="ad-text-xs ad-text-muted">{prefix} —</span>;
  }

  const ago = Math.floor((now - ts) / 60_000);
  const full = formatDateTimeSeconds(ts);
  const relative =
    ago < -1 ? full
      : ago < 1 ? '刚刚'
      : ago < 60 ? `${ago} 分钟前`
      : ago < 60 * 24 ? `${Math.floor(ago / 60)} 小时前`
      : `${Math.floor(ago / (60 * 24))} 天前`;

  return (
    <Tooltip title={full}>
      <span className="ad-text-xs ad-text-muted data-freshness-hint">
        {prefix} {relative}
      </span>
    </Tooltip>
  );
}

type ReadQuery = Pick<UseQueryResult, 'isError' | 'error' | 'data' | 'dataUpdatedAt' | 'isFetching' | 'refetch'>;

function accessDenied(error: unknown) {
  const status = (error as { response?: { status?: number } } | null)?.response?.status;
  return status === 401 || status === 403;
}

export function readableData<T>(query: { data: T; error: unknown }): T | undefined {
  return accessDenied(query.error) ? undefined : query.data;
}

/** Keep read retries separate from actions that trigger a new collection job. */
export function QueryStatusAlert({ label, query }: { label: string; query: ReadQuery }) {
  if (!query.isError) return null;
  const denied = accessDenied(query.error);
  const snapshot = !denied && query.data != null;
  const at = query.dataUpdatedAt > 0 ? formatDateTimeSeconds(query.dataUpdatedAt) : '';
  const message = denied ? `无权查看${label}` : snapshot
    ? `${label}刷新失败，显示上次成功读取的结果${at ? `（${at}）` : ''}`
    : `${label}加载失败`;
  return (
    <Alert className="ad-mb-3" type={snapshot ? 'warning' : 'error'} showIcon message={message}
      action={!denied && <Button size="small" loading={query.isFetching} onClick={() => void query.refetch()}
        aria-label={`重试读取${label}`}>重试</Button>}
    />
  );
}
