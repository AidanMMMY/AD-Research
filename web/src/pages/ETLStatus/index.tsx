import { useState } from 'react';
import { Button, Table, Select, Input, Pagination } from 'antd';
import { useQuery } from '@tanstack/react-query';
import { etlApi } from '@/api/etl';
import { QueryStatusAlert, readableData } from '@/components/DataFreshnessHint';
import LastUpdated from '@/components/LastUpdated';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import Panel from '@/components/Panel';
import SectionHeading from '@/components/SectionHeading';
import FilterToolbar from '@/components/FilterToolbar';
import EmptyState from '@/components/EmptyState';
import LoadingBlock from '@/components/LoadingBlock';
import './styles.css';
import StatusTag from '@/components/StatusTag';
import { useDebounce } from '@/hooks/useDebounce';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { formatDateTime } from '@/utils/datetime';

const STATUS_OPTIONS = [
  { label: '全部', value: '' },
  { label: '成功', value: 'success' },
  { label: '运行中', value: 'running' },
  { label: '失败', value: 'failed' },
  { label: '等待中', value: 'pending' },
  { label: '跳过', value: 'skipped' },
];

export default function ETLStatus() {
  const isMobile = useIsMobile();
  const [status, setStatus] = useState('');
  const [jobName, setJobName] = useState('');
  // Mobile row-list paginates client-side (desktop table paginates
  // internally over the same ≤50-item payload).
  const [etlPage, setEtlPage] = useState(1);
  // Apple Design #1 Response — debounce the query so each keystroke doesn't
  // fire a request; only the settled value (after 300 ms of idle) hits the
  // network, keeping the input feel instant while saving the backend.
  const debouncedJobName = useDebounce(jobName.trim(), 300);
  const query = useQuery({
    queryKey: ['etl-status', status, debouncedJobName],
    queryFn: () =>
      etlApi
        .status({
          status: status || undefined,
          job_name: debouncedJobName || undefined,
          limit: 50,
        })
        .then(({data}) => {
          if (!Array.isArray(data?.items)) throw new Error('Invalid ETL log response');
          return data;
        }),
  });

  const data = readableData(query);
  const editing = debouncedJobName !== jobName.trim();
  const page = Math.min(etlPage, Math.ceil((data?.items.length ?? 0) / 20) || 1);
  const filtered = !!(status || debouncedJobName);

  const columns = [
    { title: '任务名称', dataIndex: 'job_name' },
    {
      title: '状态',
      dataIndex: 'status',
      render: (v: string) => <StatusTag status={v} />,
    },
    {
      title: '记录数',
      dataIndex: 'records_count',
      // #15 Typography — tabular figures keep numeric columns aligned.
      render: (v?: number) =>
        v == null ? '-' : <span className="tabular-nums">{v.toLocaleString()}</span>,
    },
    {
      title: '错误信息',
      dataIndex: 'error_msg',
      render: (v?: string) => v || '-',
    },
    {
      title: '开始时间',
      dataIndex: 'start_time',
      render: (v?: string) => formatDateTime(v),
    },
    {
      title: '结束时间',
      dataIndex: 'end_time',
      render: (v?: string) => formatDateTime(v),
    },
    {
      title: '创建时间',
      dataIndex: 'created_at',
      render: (v?: string) => formatDateTime(v),
    },
  ];

  return (
    <PageShell maxWidth="wide">
      <PageHeader
        title="ETL 状态"
        description="按创建时间倒序展示最近 50 条匹配记录。任务名需完整匹配，时间为北京时间。"
        extra={data && <LastUpdated at={query.dataUpdatedAt} prefix="日志读取于" />}
      />

      <SectionHeading title="近期 ETL 日志" action={!query.isError &&
        <Button size="small" loading={query.isFetching} disabled={editing} onClick={() => void query.refetch()}>
          刷新日志
        </Button>} />
      <Panel variant="default" padding="md">
        <FilterToolbar className="etl-status__filters">
          <Input
            aria-label="完整任务名称"
            placeholder="完整任务名称"
            value={jobName}
            onChange={(e) => {setJobName(e.target.value); setEtlPage(1);}}
            className="admin-filter-input"
            allowClear
          />
          <Select
            aria-label="运行状态"
            placeholder="状态"
            value={status}
            onChange={value => {setStatus(value ?? ''); setEtlPage(1);}}
            options={STATUS_OPTIONS}
            className="admin-filter-select"
            allowClear
          />
        </FilterToolbar>

        {!editing && <QueryStatusAlert label="ETL 日志" query={query} />}
        {editing || query.isPending ? (
          <LoadingBlock size="md" label="正在读取日志" />
        ) : !data || (query.isError && !data.items.length) ? null
          : !data.items.length ? (
            <EmptyState title={filtered ? '没有匹配的 ETL 日志' : '暂无 ETL 日志'}
              description={filtered ? '请核对完整任务名或清除筛选条件。' : '尚未找到管道运行记录。'}
              action={filtered && <Button onClick={() => {setJobName(''); setStatus(''); setEtlPage(1);}}>清除筛选</Button>} />
          ) : isMobile ? (
            <>
              <div className="row-list">
                {data.items
                  .slice((page - 1) * 20, page * 20)
                  .map(r => (
                    <div key={r.id} className="hairline-row etl-mrow">
                      <div className="etl-mrow__main">
                        <div className="etl-mrow__title">{r.job_name}</div>
                        <div className="etl-mrow__meta">
                          <StatusTag status={r.status} />
                          <span>{formatDateTime(r.start_time)}</span>
                          {r.error_msg && (
                            <span className="etl-mrow__error" title={r.error_msg}>
                              {r.error_msg}
                            </span>
                          )}
                        </div>
                      </div>
                      <div className="etl-mrow__side tabular-nums">
                        {r.records_count == null ? '-' : r.records_count.toLocaleString()}
                      </div>
                    </div>
                  ))}
              </div>
              <Pagination
                current={page}
                pageSize={20}
                total={data.items.length}
                onChange={setEtlPage}
                size="small"
                showSizeChanger={false}
                className="etl-status__pagination"
              />
            </>
        ) : (
        <Table
          dataSource={data.items}
          columns={columns}
          rowKey="id"
          pagination={{ current: page, pageSize: 20, onChange: setEtlPage, showSizeChanger: false }}
          scroll={{ x: 'max-content' }}
        />
        )}
      </Panel>
    </PageShell>
  );
}
