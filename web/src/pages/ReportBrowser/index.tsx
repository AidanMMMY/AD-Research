import { useSearchParams } from 'react-router-dom';
import { Retry } from '@/components/workflow/ResearchTools';
import { useMemo, useState } from 'react';
import { Table, Button, Space, Modal, Form, Select, Input, DatePicker, message } from 'antd';
import ThemeTag, { ThemeTagVariant } from '@/components/ThemeTag';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import FilterToolbar from '@/components/FilterToolbar';
import EmptyState from '@/components/EmptyState';
import {
  EyeOutlined,
  DownloadOutlined,
  PlusOutlined,
  FileTextOutlined,
  SearchOutlined,
  ReloadOutlined,
  CalendarOutlined,
} from '@ant-design/icons';
import { useQuery } from '@tanstack/react-query';
import type { Dayjs } from 'dayjs';
import { reportApi, poolApi } from '@/api';
import { useReports } from '@/hooks/useReportStatus';
import { useIsMobile } from '@/hooks/useBreakpoint';
import type { ReportMetadata } from '@/types/report';

const REPORT_BROWSER_PAGE_STYLE = `
@media (max-width: 767px) {
  .report-browser__filters .filter-toolbar__filters {
    flex-wrap: nowrap;
    overflow-x: auto;
    -webkit-overflow-scrolling: touch;
    scrollbar-width: none;
    width: 100%;
  }
  .report-browser__filters .filter-toolbar__filters::-webkit-scrollbar {
    display: none;
  }
  .report-browser__filters .filter-toolbar__filters > * {
    flex: 0 0 auto;
  }
  .report-browser__filters .ant-select { min-width: 140px; }
  .report-browser__filters .ant-picker { min-width: 240px; }
  .report-browser__filters .ant-input-affix-wrapper { min-width: 180px; }

  .report-browser-mrow:active {
    background: var(--bg-active);
  }
  .report-browser-mrow__main {
    flex: 1 1 auto;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  button.report-browser-mrow__title {
    background: transparent;
    border: 0;
    text-align: left;
    padding: 6px 0;
    cursor: pointer;
  }
  .report-browser-mrow__title {
    font-size: var(--text-body-size);
    font-weight: 500;
    color: var(--text-primary);
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .report-browser-mrow__meta {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--space-1) var(--space-2);
    font-size: var(--text-small-size);
    color: var(--text-tertiary);
  }
}
`;

type ReportStatusFilter = 'all' | ReportMetadata['status'];

const STATUS_FILTERS: { value: ReportStatusFilter; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'pending', label: '待处理' },
  { value: 'running', label: '运行中' },
  { value: 'done', label: '已完成' },
  { value: 'failed', label: '失败' },
];

const TYPE_FILTERS: { value: 'all' | string; label: string }[] = [
  { value: 'all', label: '全部类型' },
  { value: 'pool_weekly', label: '池周报' },
  { value: 'daily', label: '日报' },
];

const typeLabel = (v: string): string =>
    TYPE_FILTERS.find((t) => t.value === v)?.label ?? v;

export default function ReportBrowser() {
  const isMobile = useIsMobile();
  const [selectedReport, setSelectedReport] = useState<ReportMetadata | null>(null);
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [form] = Form.useForm();

  const [query] = useSearchParams();
  const [downloading,setDownloading]=useState<number>();
  const download = async (record:ReportMetadata)=>{
    if(downloading!==undefined)return;
    setDownloading(record.id);
    try {
      const {data}=await reportApi.download(record.id);
      if(!data.size) throw new Error('Empty report');
      const href=URL.createObjectURL(data);
      const link=document.createElement('a');
      link.href=href;
      link.download='report-'+record.id+'.'+record.format;
      link.click();
      window.setTimeout(()=>URL.revokeObjectURL(href),30000);
    } catch { message.error('报告下载失败，请核对生成状态后重试'); }
    finally { setDownloading(undefined); }
  };

  // Filter state — client-side only, no backend changes.
  const [statusFilter, setStatusFilter] = useState<ReportStatusFilter>('all');
  const [typeFilter, setTypeFilter] = useState<string>('all');
  const [dateRange, setDateRange] = useState<[Dayjs | null, Dayjs | null] | null>(null);
  const [searchText, setSearchText] = useState('');

  // useReports polls every 2s while any in-flight report exists and
  // automatically stops polling once all rows reach a terminal state
  // (handled inside the hook by inspecting the latest data).
  const { data: reports, refetch, isLoading, isError } = useReports();
  const [submitting, setSubmitting] = useState(false);
  const poolId = Number(query.get('pool'));

  const { data: pools } = useQuery({
    queryKey: ['pools-for-report'],
    queryFn: () => poolApi.list().then((r) => r.data),
  });

  const handleGenerate = async (values: { report_type: string; pool_id: number }) => {
    if(submitting) return;
    setSubmitting(true);
    try {
      await reportApi.generate({
        report_type: values.report_type,
        pool_id: values.pool_id,
        format: 'html',
      });
      message.success('报告生成任务已提交');
      setIsModalOpen(false);
      form.resetFields();
      refetch();
    } catch {
      message.error('提交未确认，请先刷新列表核对');
    } finally { setSubmitting(false); }
  };

  const handleReset = () => {
    setStatusFilter('all');
    setTypeFilter('all');
    setDateRange(null);
    setSearchText('');
  };

  const statusVariants: Record<string, ThemeTagVariant> = {
    pending: 'default',
    running: 'accent',
    done: 'success',
    failed: 'error',
  };

  const columns = [
    { title: '类型', dataIndex: 'report_type', width: 120, render: typeLabel },
    { title: '日期', dataIndex: 'report_date', width: 120 },
    { title: '格式', dataIndex: 'format', width: 80 },
    {
      title: '状态',
      dataIndex: 'status',
      width: 100,
      render: (v: string) => <ThemeTag variant={statusVariants[v] || 'default'}>{v}</ThemeTag>,
    },
    {
      title: '操作',
      width: 180,
      render: (_: unknown, record: ReportMetadata) => (
        <Space>
          {/* 预览面板仅 status==='done' 才挂载，非 done 行禁用预览按钮，
              避免点了没反应的假 affordance */}
          <Button
            type="link"
            icon={<EyeOutlined />}
            disabled={record.status !== 'done'}
            onClick={() => setSelectedReport(record)}
          >
            预览
          </Button>
          {record.status === 'done' && (
            <Button type="link" icon={<DownloadOutlined />} loading={downloading===record.id} onClick={()=>void download(record)}>下载</Button>
          )}
        </Space>
      ),
    },
  ];

  const reportList = useMemo(()=>reports||[],[reports]);

  // Counts per status (unfiltered) drive the chip badges.
  const statusCounts = useMemo(() => {
    const counts: Record<ReportStatusFilter, number> = {
      all: reportList.length,
      pending: 0,
      running: 0,
      done: 0,
      failed: 0,
    };
    for (const r of reportList) {
      if (r.status in counts) {
        counts[r.status as ReportStatusFilter] += 1;
      }
    }
    return counts;
  }, [reportList]);

  // Apply status + type + date + text filters client-side.
  const filteredReports = useMemo(() => {
    const needle = searchText.trim().toLowerCase();
    return reportList.filter((r) => {
      if (statusFilter !== 'all' && r.status !== statusFilter) return false;
      if (typeFilter !== 'all' && r.report_type !== typeFilter) return false;
      if (dateRange && dateRange[0] && dateRange[1]) {
        if (r.report_date < dateRange[0].format('YYYY-MM-DD')) return false;
        if (r.report_date > dateRange[1].format('YYYY-MM-DD')) return false;
      }
      if (needle) {
        const hay = `${r.report_type} ${r.report_date}`.toLowerCase();
        if (!hay.includes(needle)) return false;
      }
      return true;
    });
  }, [reportList, statusFilter, typeFilter, dateRange, searchText]);

  const hasActiveFilter =
    statusFilter !== 'all' || typeFilter !== 'all' || !!dateRange || !!searchText.trim();
  const isEmptyFiltered = filteredReports.length === 0;

  return (
    <PageShell className="rf-work" maxWidth="wide">
      <style>{REPORT_BROWSER_PAGE_STYLE}</style>
      <PageHeader
        eyebrow="研究"
        title="组合报告"
        description="浏览和下载已生成的组合报告，支持按标的池定制报告"
      />

      {/* 状态 chips 与筛选控件合并为一条工具栏（2026-08-25：原两条
          FilterToolbar 上下堆叠，视觉割裂） */}
      {poolId>0 && pools && <div className="rf-strip">
        {pools.some(p=>p.id===poolId) ? <><span>待生成 · {pools.find(p=>p.id===poolId)?.name}</span>
          <Button onClick={()=>setIsModalOpen(true)}>核对报告参数</Button></> : '所选标的池已不可用'}
      </div>}
      <FilterToolbar
        total={`共 ${filteredReports.length} 条`}
        className="report-browser__filters"
        extra={
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setIsModalOpen(true)}>
            生成报告
          </Button>
        }
      >
        {STATUS_FILTERS.map((s) => (
          <button
            key={s.value}
            type="button"
            onClick={() => setStatusFilter(s.value)}
            className={`ad-status-chip ${statusFilter === s.value ? 'ad-status-chip--active' : ''}`}
            aria-pressed={statusFilter === s.value}
          >
            <span>{s.label}</span>
            <span className="tabular-nums">{statusCounts[s.value]}</span>
          </button>
        ))}
        <Select
          className="ad-w-full"
          value={typeFilter}
          onChange={setTypeFilter}
          options={TYPE_FILTERS}
        />
        <DatePicker.RangePicker
          className="ad-w-full"
          value={dateRange as [Dayjs, Dayjs] | null}
          onChange={(v) => setDateRange(v)}
          placeholder={['报告日期 起', '报告日期 止']}
          suffixIcon={<CalendarOutlined />}
        />
        <Input
          className="ad-w-full"
          placeholder="搜索类型或日期"
          allowClear
          prefix={<SearchOutlined />}
          value={searchText}
          onChange={(e) => setSearchText(e.target.value)}
        />
        <Button icon={<ReloadOutlined />} onClick={handleReset} disabled={!hasActiveFilter}>
          重置
        </Button>
      </FilterToolbar>

      {isError ? <Retry label="组合报告" onRetry={refetch} /> : isLoading ? <p role="status">读取报告中…</p> : reportList.length === 0 ? (
        <EmptyState
          icon={<FileTextOutlined />}
          title="暂无报告"
          description="点击右上角按钮生成第一份报告"
        />
      ) : isEmptyFiltered ? (
        <EmptyState
          icon={<FileTextOutlined />}
          title="没有符合条件的报告"
          description="尝试调整或重置筛选条件"
          action={
            <Button onClick={handleReset} disabled={!hasActiveFilter}>
              重置筛选
            </Button>
          }
        />
      ) : isMobile ? (
        <div className="row-list">
          {filteredReports.map((r) => (
            <div key={r.id} className="hairline-row report-browser-mrow">
              <div className="report-browser-mrow__main">
                {r.status === 'done' ? (
                  <button type="button" className="report-browser-mrow__title"
                    aria-label={`预览${typeLabel(r.report_type)} ${r.report_date}`}
                    onClick={() => setSelectedReport(r)}>
                    {typeLabel(r.report_type)} · {r.report_date}
                  </button>
                ) : (
                  <span className="report-browser-mrow__title">
                    {typeLabel(r.report_type)} · {r.report_date}
                  </span>
                )}
                <div className="report-browser-mrow__meta">
                  <ThemeTag variant={statusVariants[r.status] || 'default'}>{r.status}</ThemeTag>
                  <span>{r.format}</span>
                  {r.status === 'done' && (
                    <Button type="link" size="small" loading={downloading===r.id}
                      onClick={e=>{e.stopPropagation();void download(r);}}>下载</Button>
                  )}
                </div>
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div className="ad-table-scroll ad-table-sticky">
          <Table
            dataSource={filteredReports}
            columns={columns}
            rowKey="id"
            scroll={{ x: 'max-content' }}
            pagination={false}
          />
        </div>
      )}

      {selectedReport && <ReportPreview record={selectedReport} close={()=>setSelectedReport(null)} />}

      <Modal
        title="生成报告"
        confirmLoading={submitting}
        open={isModalOpen}
        onCancel={() => setIsModalOpen(false)}
        onOk={() => form.submit()}
      >
        <Form form={form} onFinish={handleGenerate} layout="vertical">
          <Form.Item name="report_type" label="报告类型" rules={[{ required: true }]} initialValue="pool_weekly">
            <Select options={[
              { label: '池周报', value: 'pool_weekly' },
              { label: '日报', value: 'daily' },
            ]} />
          </Form.Item>
          <Form.Item initialValue={pools?.find(p=>p.id===poolId)?.id} name="pool_id" label="标的池" rules={[{ required: true }]}>
            <Select
              options={pools?.map((p) => ({ label: p.name, value: p.id }))}
            />
          </Form.Item>
        </Form>
      </Modal>
    </PageShell>
  );
}

function ReportPreview({record,close}:{record:ReportMetadata;close:()=>void}) {
  const preview=useQuery({
    queryKey:['report-preview',record.id], retry:false,gcTime:0,refetchOnWindowFocus:false,
    queryFn:async ({signal})=>{
      const {data}=await reportApi.download(record.id,signal);
      const body=await data.text();
      if(!body.trim())throw new Error('Empty report');
      return body;
    },
  });
  return <Modal open onCancel={close} title={typeLabel(record.report_type)+' · '+record.report_date}
    width="min(1000px, 96vw)" footer={null}>
    {preview.isError ? <Retry label="报告内容" onRetry={preview.refetch} /> : preview.isPending ?
      <p role="status">读取报告中…</p> : record.format==='html' ?
      <iframe className="ad-preview-frame" title="组合报告预览" sandbox="" referrerPolicy="no-referrer"
        srcDoc={`<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">`+preview.data} />
      : <pre className="rf-text">{preview.data}</pre>}
  </Modal>;
}
