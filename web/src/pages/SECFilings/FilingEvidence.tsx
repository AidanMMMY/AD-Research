import { useSearchParams } from 'react-router-dom';
import { useSecFilingDetail, type SecFiling } from '@/api/secFilings';

const LABELS: Record<string, string> = {
  Assets: '资产总额',
  Liabilities: '负债总额',
  StockholdersEquity: '股东权益',
  StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest: '股东权益（含少数股东）',
  Revenues: '收入',
  Revenue: '收入',
  RevenueFromContractWithCustomerExcludingAssessedTax: '客户合同收入（不含代征税）',
  RevenueFromContractWithCustomerIncludingAssessedTax: '客户合同收入（含代征税）',
  ProfitLoss: '损益',
  NetIncomeLoss: '净利润或亏损',
};

function groupDigits(value: string) {
  // Keep the provider precision. Number() would round large XBRL integers.
  const [integer, fraction] = value.split('.');
  const whole = integer.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return fraction ? whole + '.' + fraction : whole;
}

function samePeriod(a: SecFiling, b: SecFiling) {
  return a.cik === b.cik && a.report_period === b.report_period &&
    a.form_type.replace(/\/A$/, '') === b.form_type.replace(/\/A$/, '');
}

export default function FilingEvidence({ row }: { row: SecFiling }) {
  const [query, setQuery] = useSearchParams();
  const selected = query.get('version');
  const setSelected = (id: number) => {
    const next = new URLSearchParams(query);
    if (id === row.id) next.delete('version');
    else next.set('version', String(id));
    setQuery(next, { replace: true, preventScrollReset: true });
  };
  const root = useSecFilingDetail(row.id);
  const related = root.data?.related_filings?.filter(item => samePeriod(row, item)) ?? [];
  const current = related.find(item => String(item.id) === selected) ?? row;
  const version = useSecFilingDetail(current.id === row.id ? null : current.id);
  const request = current.id === row.id ? root : version;
  const { data } = request;
  const valid = data && samePeriod(current, data) && data.id === current.id &&
    data.accession_number === current.accession_number;
  const facts = valid && data.extraction_status === 'success' ? data.evidence ?? [] : [];
  const conflicts = data?.conflicting_contexts ?? 0;
  const excluded = data?.excluded_observations ?? 0;

  return (
    <section id={`sec-proof-${row.id}`} className="sec-proof" aria-label="本期申报证据">
      <header>
        <strong>{row.ticker} · {row.report_period ?? '报告期未知'}</strong>
        <span>申报主体 CIK {row.cik}</span>
      </header>
      {selected && root.isSuccess && selected !== String(current.id) &&
        <p role="status">未匹配到指定版本，当前显示列表选中的申报。</p>}
      {related.length > 0 && <>
        <div className="sec-proof__versions" role="group" aria-label="同主体同报告期的申报">
          {[row, ...related].map(item => (
            <button type="button" key={item.id} aria-pressed={item.id === current.id}
              onClick={() => setSelected(item.id)}>
              {item.form_type.endsWith('/A') ? '修订版' : '正本'} · {item.filing_date} · {item.accession_number}
            </button>
          ))}
        </div>
        <p>同主体、同类表单与期末。修订可能只涉及部分内容，需分别核对原件。</p>
      </>}
      <div className="sec-proof__source">
        <strong>{current.form_type} · {current.filing_date} 申报</strong>
        {current.filing_url
          ? <a href={current.filing_url} target="_blank" rel="noopener noreferrer">
            {current.accession_number} · SEC 原件 ↗
          </a> : <span>{current.accession_number} · 原件链接待核实</span>}
      </div>
      <div aria-live="polite">
        {request.isError ? (
          <p role="alert">本份申报读取失败。 <button type="button" onClick={() => request.refetch()}>重试</button></p>
        ) : request.isLoading ? (
          <p role="status">正在读取已收录的申报…</p>
        ) : !valid ? (
          <p>申报身份未核实，请核对原件。</p>
        ) : <>
          {!related.length && <p>{!row.report_period ? '缺报告期，无法匹配其他版本。'
            : row.form_type.endsWith('/A') ? '本库暂未匹配到同一期正本。'
              : '本库暂未匹配到同一期其他版本。'}</p>}
          {facts.length > 0 ? <>
            <p>仅展示本份申报中核对过的 XBRL 数值，保留原币与原单位。单季与累计区间分别列示。</p>
            <dl>{facts.map(fact => (
              <div key={[fact.namespace, fact.concept, fact.unit, fact.period_start].join('/')}>
                <dt>{LABELS[fact.concept] ?? fact.concept}<small>{fact.namespace} · {fact.concept}</small></dt>
                <dd>{fact.period_start ? `${fact.period_start} 至 ${data.report_period}` : `截至 ${data.report_period}`}</dd>
                <dd><strong>{groupDigits(fact.value)}</strong> {fact.unit}</dd>
              </div>
            ))}</dl>
          </> : <p>{data.extraction_status === 'pending' ? '本份申报的 XBRL 数值待提取。'
            : data.extraction_status === 'failed' ? '本份申报提取失败，请先查阅原件。'
              : '本份申报暂无可核实的 XBRL 数值。'}</p>}
          {(conflicts > 0 || excluded > 0) &&
            <p>{conflicts} 组数值冲突，{excluded} 条缺少可核对的依据，均未列入。</p>}
        </>}
      </div>
    </section>
  );
}
