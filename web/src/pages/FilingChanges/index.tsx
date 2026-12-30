import ReviewDraft from '@/components/ReviewDraft';
import { ResearchLinks } from '@/components/workflow/ResearchTools';
import { useQuery } from '@tanstack/react-query';
import { Alert, Button, Input, Space, Tag } from 'antd';
import { Link, useSearchParams } from 'react-router-dom';
import client from '@/api/client';
import LoadingBlock from '@/components/LoadingBlock';
import PageHeader from '@/components/PageHeader';
import PageShell from '@/components/PageShell';
import Panel from '@/components/Panel';
import { draftExcerpt, periods } from './draft';
import './styles.css';

const topics = { all: '全部', numbers: '数字变化', risk: '风险', operations: '经营', finance: '财务', before: '仅基期', after: '仅本期' };
const kinds = { numbers: '数字变化', before: '仅见于基期', after: '仅见于本期' };
interface Version {
  id: number;
  fiscal_year: number;
  title: string;
  published: string;
  announcement_id: string;
  source_url: string | null;
  extraction_status: string;
}
interface Source extends Version {
  has_text: boolean;
  limited: boolean;
  text_length: number;
}
interface Comparison {
  versions: Version[];
  previous: Source | null;
  current: Source | null;
  status: 'compared' | 'insufficient' | 'missing_text';
  changes: { kind: keyof typeof kinds; before: string | null; after: string | null }[];
  total: number;
}

function FilingSource({ symbol, label, source, versions, select }: {
  symbol: string;
  label: string;
  source: Source | null;
  versions: Version[];
  select: (id: string) => void;
}) {
  return (
    <Panel title={label} extra={source?.source_url &&
      <a href={source.source_url} target="_blank" rel="noopener noreferrer">查看原始 PDF ↗</a>}>
      {source ? <>
        <select aria-label={label + '版本'} value={source.id} onChange={e => select(e.target.value)}>
          {versions.map(v => <option key={v.id} value={v.id}>
            {v.fiscal_year} 财年 · {v.published} · {v.announcement_id}
            {v.extraction_status !== 'extracted' && '（未提取）'}
          </option>)}
        </select>
        <p>{source.title}</p>
        <p className="filing-note">
          披露于 {source.published} · 公告 {source.announcement_id}
          {!source.source_url && ' · 原文链接无法核实'}
        </p>
        {source.has_text ? <Tag color={source.limited ? 'orange' : 'blue'}>
          入库 {source.text_length.toLocaleString()} 字{source.limited && ' · 可能截断'}
        </Tag> : <Tag color="orange">缺少可用正文</Tag>}
        {source.has_text && <p><Link to={'/research-desk?symbol=' + symbol + '&track=1&report=' + source.id}>
          查找经营目标 →
        </Link></p>}
      </> : <span className="filing-note">未找到符合条件的报告</span>}
    </Panel>
  );
}

function Evidence({ year, text }: { year?: number; text: string | null }) {
  return <div>
    <span className="filing-note">{year} 财年</span>
    <p>{text ? text.split(/([+-]?\d[\d,]*(?:\.\d+)?%?)/g).map((part, i) =>
      i % 2 ? <mark key={i}>{part}</mark> : part) : '未匹配到相同句子'}</p>
  </div>;
}

const symbolPattern = /^[0-9]{6}\.(SH|SZ|BJ)$/;

export default function FilingChanges() {
  const [search, setSearch] = useSearchParams();
  const symbol = (search.get('symbol') ?? '').trim().toUpperCase();
  const period = search.get('type') || 'annual';
  const topic = search.get('topic') || 'all';
  const keyword = search.get('keyword') || '';
  const valid = symbolPattern.test(symbol);
  const params = {
    ts_code: symbol,
    adjunct_type: period,
    topic,
    keyword: keyword || undefined,
    current_id: search.get('current') || undefined,
    previous_id: search.get('previous') || undefined,
  };
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['cninfo-reports', 'changes', params],
    enabled: valid,
    queryFn: async ({ signal }) =>
      (await client.get<Comparison>('/cninfo-reports/changes', { params, signal })).data,
    staleTime: 60_000,
    retry: false,
  });
  const origin = search.get('from_case');
  const caseId = origin && /^[1-9]\d*$/.test(origin) && Number.isSafeInteger(+origin) ? origin : null;
  const base = { symbol, type: period, topic, ...(keyword ? { keyword } : {}) };
  const pair = { ...base, ...(caseId && {from_case:caseId}) };
  const returnPath = caseId ? '/research-desk?' + new URLSearchParams({case:caseId, case_code:symbol}) : null;
  const latest = data?.versions.map(v => v.published).sort().pop();
  const years = new Set(data?.versions.map(v => v.fiscal_year));
  return (
    <PageShell className="rf-work filing-changes">
      <PageHeader eyebrow="公司披露" title="报告变化对比"
        description="核对同一家公司两份同类报告中的数字与措辞。默认选择最近两个有记录财年的最新版本。"
        extra={<Space wrap>
          {returnPath && <Link to={returnPath}>返回原判断</Link>}
          <Link to={valid ? '/cninfo-reports?' + new URLSearchParams({symbol,type:period}) : '/cninfo-reports'}>报告库</Link>

        </Space>} />
      {valid && <ResearchLinks symbol={symbol} omit="变化对比" />}
      <Panel>
        <form className="filing-controls" onSubmit={event => {
          event.preventDefault();
          const value = new FormData(event.currentTarget).get('symbol');
          setSearch({ ...base, symbol: String(value).trim().toUpperCase() });
        }}>
          <Input key={symbol} aria-label="证券代码" name="symbol" defaultValue={symbol}
            placeholder="600519.SH" maxLength={12} required />
          <select aria-label="报告类型" value={period} onChange={e => setSearch({ ...pair, type: e.target.value })}>
            {Object.entries(periods).map(([value, label]) => <option value={value} key={value}>{label}</option>)}
          </select>
          <Button htmlType="submit" type="primary">对比报告</Button>
        </form>
        <Space wrap className="filing-note">
          年报示例
          <Link to="/filing-changes?symbol=000333.SZ">美的集团</Link>
          <Link to="/filing-changes?symbol=000002.SZ">万科 A</Link>
          {data && <span>匹配 {years.size} 个财年 · {data.versions.length} 个版本{latest && ' · 最近披露 ' + latest}</span>}
        </Space>
      </Panel>
      {symbol && !valid && <Alert type="warning" message="请输入六位代码和交易所后缀，例如 600519.SH" />}
      {isLoading && <LoadingBlock label="正在比对已提取的正文" />}
      {isError && <Alert type="error" message="对比失败，请检查版本选择或稍后重试"
        action={<Space><Button onClick={() => setSearch({ symbol })}>重置版本</Button>
          <Button onClick={() => refetch()}>重试</Button></Space>} />}
      {data && <>
        <div className="filing-pair">
          <FilingSource symbol={symbol} label="基期" source={data.previous}
            versions={data.versions.filter(v => v.fiscal_year < (data.current?.fiscal_year ?? 0))}
            select={previous => setSearch({ ...pair, current: String(data.current?.id), previous })} />
          <FilingSource symbol={symbol} label="本期" source={data.current} versions={data.versions}
            select={current => setSearch({ ...pair, current })} />
        </div>
        {data.current && data.previous && <p className="filing-note">
          同一公司跨期披露，独立印证和修订关系未知。
          {[data.previous,data.current].map(v=>{
            const count = data.versions.filter(other=>other.fiscal_year===v.fiscal_year).length;
            return count > 1 && <span key={v.id}>{v.fiscal_year} 财年有 {count} 条目录记录，先核对所选公告的适用版本。</span>;
          })}
        </p>}
        {data.status === 'insufficient' && <Alert type="info"
          message="同类报告不足两期，请更换本期版本、报告类型或证券。" />}
        {data.status === 'missing_text' && <Alert type="warning"
          message="缺少可用正文，无法判断变化。可打开原始 PDF 核对，或手动选择其他版本。" />}
        <p className="filing-note">仅查最近 100 条同类记录，按标题核对财年，排除摘要。每份最多比较前 50 万字中最先出现的 2 万个不同中文句段，每段 4–320 字。
          提取完整性与页码无法核实。数字按句式匹配，单位、币种及统计口径请回原文确认。单侧出现也可能源于换行或漏提。</p>
        {data.status === 'compared' && <Panel title="原文摘录">
          <form className="filing-needle" onSubmit={e => {
            e.preventDefault();
            const next = new URLSearchParams(search);
            const value = String(new FormData(e.currentTarget).get('keyword') || '').trim();
            if (value) next.set('keyword', value);
            else next.delete('keyword');
            setSearch(next, {replace:true});
          }}>
            <Input key={keyword} aria-label="差异关键词" placeholder="查找差异，例如毛利率、减值、海外收入" name="keyword" defaultValue={keyword} maxLength={48} />
            <Button htmlType="submit">查找差异</Button>
            {keyword && <Button onClick={() => {
              const next = new URLSearchParams(search);
              next.delete('keyword');
              setSearch(next, {replace:true});
            }}>清除</Button>}
          </form>
          <Space wrap>
            {Object.entries(topics).map(([value, label]) =>
              <Button key={value} aria-pressed={topic === value} type={topic === value ? 'primary' : 'default'}
                onClick={() => setSearch({ ...Object.fromEntries(search), topic: value })}>{label}</Button>)}
          </Space>
          <p className="filing-note" role="status">{data.total
            ? '匹配 ' + data.total + ' 项差异，展示 ' + data.changes.length + ' 项'
            : '在本次提取和筛选范围内未匹配到差异'}</p>
          {data.changes.map((change, i) => {
            const text = draftExcerpt(symbol, period, data.previous, data.current, change);
            return <article className="filing-change" key={i}>
              <Tag>{kinds[change.kind]}</Tag>
              <div className="filing-pair">
                <Evidence year={data.previous?.fiscal_year} text={change.before} />
                <Evidence year={data.current?.fiscal_year} text={change.after} />
              </div>
              {text && <Link className="filing-draft" to={returnPath || '/research-desk?symbol='+symbol}
                state={{filing:{caseId,text}}}>
                {returnPath ? '带回原判断核对' : '用这处差异起草私人判断'} →
              </Link>}
              <ReviewDraft label="质疑这处变化" question="这处差异能支持什么判断？先核对两期的时间、单位、口径与修订，再列替代解释及需要回查的证据。单侧未匹配不能认定新增或取消。"
                evidence={([['基期', data.previous, change.before], ['本期', data.current, change.after]] as const)
                  .map(([periodLabel, source, quote]) => [periodLabel, symbol, source?.title, source?.published,
                    source?.announcement_id, source?.limited ? '可能截断' : '仅摘录', quote || '未匹配'].join(' · '))} />
            </article>;
          })}
        </Panel>}
      </>}
    </PageShell>
  );
}
