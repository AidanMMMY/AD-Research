import { relatedPath } from '@/navigation';
import { ResearchLinks } from '@/components/workflow/ResearchTools';
import { useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Alert, Button, Input } from 'antd';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import Panel from '@/components/Panel';
import { decimal, reverseDcf, stressTest, type Assumptions } from './calculate';
import './styles.css';

const sample = {
  date: '2026-09-30', currency: '人民币', marketCap: '1200', netDebt: '80',
  fcff: '60', years: '5', wacc: '9', terminal: '2.5',
};
const fields = {
  marketCap: '总市值', netDebt: '净债务', fcff: '基期 FCFF', years: '预测期（年）',
  wacc: 'WACC（%）', terminal: '永续增长率（%）',
};
const positions = [
  { id: 1, name: '宽基基金', weight: '45', shock: '-12', foreign: false, fx: '' },
  { id: 2, name: '海外科技', weight: '25', shock: '-20', foreign: true, fx: '3' },
  { id: 3, name: '长久期债券', weight: '15', shock: '4', foreign: false, fx: '' },
];
const fmt = (n: number) => (Math.abs(n) < 1e-10 ? 0 : n).toLocaleString('zh-CN', { maximumFractionDigits: 2, minimumFractionDigits: 2 });
const pct = (n: number) => fmt(n) + '%';
const points = (n: number) => (n > 0 ? '+' : '') + fmt(n) + ' 个百分点';
const optional = (value: string) => value.trim() ? decimal(value) : null;

function Sensitivity({ inputs }: { inputs: Assumptions }) {
  const rates = [-1, 0, 1].map(delta => inputs.wacc + delta);
  const terminals = [-0.5, 0, 0.5].map(delta => inputs.terminal + delta);
  return <Panel title="隐含年增长率敏感度">
    <table className="scenario-matrix">
      <caption>行是 WACC，列是永续增长率。高亮为当前假设。</caption>
      <thead><tr><th scope="col">WACC</th>
        {terminals.map((rate, i) => <th key={i} scope="col">{pct(rate)}</th>)}
      </tr></thead>
      <tbody>{rates.map((wacc, row) => <tr key={row}>
        <th scope="row">{pct(wacc)}</th>
        {terminals.map((terminal, col) => {
          const result = reverseDcf({ ...inputs, wacc, terminal });
          return <td key={col} className={row === 1 && col === 1 ? 'scenario-base' : undefined}>
            {'error' in result ? <span title={result.error}>无解</span> : pct(result.growth)}
          </td>;
        })}
      </tr>)}</tbody>
    </table>
    <p>WACC 非正、永续增长率不低于 WACC 或超出求解区间时，该格无解。</p>
  </Panel>;
}

function Valuation({ data, update }: { data: typeof sample; update: (data: typeof sample) => void }) {
  const inputs = {
    date: data.date, marketCap: decimal(data.marketCap), netDebt: decimal(data.netDebt),
    fcff: decimal(data.fcff), years: decimal(data.years),
    wacc: decimal(data.wacc), terminal: decimal(data.terminal),
  };
  const result = reverseDcf(inputs);
  const unit = '亿' + data.currency;
  return <div className="scenario-grid scenario-valuation">
    <Panel title="估值假设" extra={<b>金额单位 · {unit}</b>}>
      <p>仅适用于现金流稳定的非金融企业。请统一币种，本页不换汇。</p>
      <div className="scenario-fields">
        <label htmlFor="scenario-date">估值基准日
          <Input id="scenario-date" autoComplete="off" type="date" value={data.date} onChange={e => update({ ...data, date: e.target.value })} />
        </label>
        <label>金额币种
          <select value={data.currency} onChange={e => update({ ...data, currency: e.target.value })}>
            {['人民币', '美元', '港元', '日元', '欧元'].map(c => <option key={c}>{c}</option>)}
          </select>
        </label>
        {(Object.keys(fields) as (keyof typeof fields)[]).map(key =>
          <label key={key} htmlFor={key}>{fields[key]}
            <Input id={key} autoComplete="off" inputMode={key === 'netDebt' || key === 'terminal' ? 'text' : 'decimal'} value={data[key]}
              onChange={e => update({ ...data, [key]: e.target.value })} />
          </label>)}
      </div>
      <p>净债务 = 有息负债 − 现金及等价物，净现金填负数。FCFF 取基准日可得的近十二个月企业自由现金流，WACC 为加权平均资本成本。</p>
      <details>
        <summary>怎样反推增长率？</summary>
        <p>以市值加净债务近似企业价值。假设每年末收取现金流，在 -99% 至 200% 间二分求解固定年增长率，使预测期和终值的折现合计等于企业价值。</p>
        <p>期末终值 = 末年 FCFF × (1 + 永续增长率) ÷ (WACC − 永续增长率)。所有现金流按 WACC 折现至基准日。</p>
      </details>
    </Panel>
    {'error' in result ? <Alert type="warning" showIcon message={result.error} /> :
      <div className="scenario-stack">
        <div className="scenario-hero" aria-live="polite">
          {inputs.date} · 未来 {inputs.years} 年 FCFF 隐含年增长率
          <strong>{pct(result.growth)}</strong>
          在这些假设下，第 {inputs.years} 年 FCFF 需达到 {fmt(result.finalFcff)} {unit}。
        </div>
        <Panel title="企业价值拆解" extra={<b>{fmt(result.ev)} {unit}</b>}>
          <div className="scenario-bar" aria-hidden="true"><span style={{ width: pctWidth(result.cashPV / result.ev * 100) }} /></div>
          <div className="scenario-pair">
            <span>预测期现值 {fmt(result.cashPV)}</span>
            <span>终值现值 {fmt(result.terminalPV)}（{pct(result.terminalPV / result.ev * 100)}）</span>
          </div>
          <p>期末终值为 {fmt(result.terminalValue)} {unit}。终值现值占比越高，越要检验长期假设。</p>
        </Panel>
        <Sensitivity inputs={inputs} />
      </div>}
  </div>;
}

const pctWidth = (n: number) => Math.min(100, n) + '%';

function Stress({ rows, update }: { rows: typeof positions; update: (rows: typeof positions) => void }) {
  const result = stressTest(rows.map(row => ({
    weight: decimal(row.weight), shock: optional(row.shock), fx: row.foreign ? optional(row.fx) : undefined,
  })));
  const change = (index: number, patch: Partial<typeof positions[number]>) =>
    update(rows.map((row, i) => i === index ? { ...row, ...patch } : row));
  return <>
    <Panel title="持仓与同步冲击" extra={<Button onClick={() => update([...rows, {
      id: rows[rows.length - 1].id + 1, name: '', weight: '', shock: '', foreign: false, fx: '',
    }])}>添加一项</Button>}>
      <p>按组合总资产填写互不重叠的多头权重。涨跌和汇率用同一期间的变动率，未知留空，确认不变填 0。</p>
      {rows.map((row, i) => {
        const contribution = result.contributions?.[i];
        return <div key={row.id} className="scenario-row" role="group" aria-label={`第 ${i + 1} 项`}>
          <label htmlFor={`scenario-name-${row.id}`}>持仓名称<Input id={`scenario-name-${row.id}`} autoComplete="off" value={row.name} placeholder={`持仓 ${i + 1}`}
            onChange={e => change(i, { name: e.target.value })} /></label>
          <label htmlFor={`scenario-weight-${row.id}`}>权重（%）<Input id={`scenario-weight-${row.id}`} inputMode="decimal" autoComplete="off" value={row.weight}
            onChange={e => change(i, { weight: e.target.value })} /></label>
          <label htmlFor={`scenario-shock-${row.id}`}>涨跌（%）<Input id={`scenario-shock-${row.id}`} autoComplete="off" value={row.shock} placeholder="未知"
            onChange={e => change(i, { shock: e.target.value })} /></label>
          <div>
            <label><input type="checkbox" checked={row.foreign} onChange={e => change(i, { foreign: e.target.checked })} /> 外币 · 汇率（%）</label>
            <Input disabled={!row.foreign} aria-label="汇率变动（%）" autoComplete="off"
              placeholder={row.foreign ? '汇率变动 %' : '本币'} value={row.foreign ? row.fx : ''}
              onChange={e => change(i, { fx: e.target.value })} />
          </div>
          <div>冲击贡献<b>{contribution === undefined ? '—' : contribution === null ? '未知' : points(contribution)}</b></div>
          <Button disabled={rows.length === 1} aria-label={`删除第 ${i + 1} 项`} onClick={() => update(rows.filter(r => r.id !== row.id))}>删除</Button>
        </div>;
      })}
      <p>贡献 = 权重 × 本币涨跌幅。外币资产的本币涨跌幅 = (1 + 资产涨跌幅) × (1 + 汇率变动) − 1。外币对本币升值填正数。</p>
    </Panel>
    {'error' in result ? <Alert type="warning" showIcon message={result.error} /> :
      <div className="scenario-grid" aria-live="polite">
        <div className="scenario-hero">
          已覆盖持仓对组合收益的贡献
          <strong>{result.impact === null ? '未知' : points(result.impact)}</strong>
          {result.unknown > 1e-10 ? '未覆盖部分风险未知，无法推算完整组合的涨跌。' : '假设冲击同时发生，期间不调仓，忽略交易成本。'}
        </div>
        <Panel title="风险覆盖范围">
          <div className="scenario-bar" aria-hidden="true"><span style={{ width: pctWidth(result.covered) }} /></div>
          <div className="scenario-pair"><b>已覆盖 {pct(result.covered)}</b><b>未覆盖 {pct(result.unknown)}</b></div>
          <p>未分配 {pct(result.unassigned)} · 缺涨跌 {pct(result.missingShock)} · 仅缺汇率 {pct(result.missingFx)}</p>
        </Panel>
      </div>}
  </>;
}

export default function Scenarios() {
  const [params] = useSearchParams();
  const symbol = params.get('symbol')?.trim();
  const desk = relatedPath('/research-desk', '/scenarios', params);
  const hasCase = desk !== '/research-desk';
  const [stress, setStress] = useState(false);
  const [data, setData] = useState(sample);
  const [rows, setRows] = useState(positions);
  const demo = stress ? rows === positions : data === sample;
  return <PageShell className="rf-work scenarios">
    <PageHeader eyebrow="私人研究" title="情景分析"
      description="本地试算 · 不上传假设。打开外部资料前请保留本页，离开会清空输入。"
      extra={hasCase ? <Link to={desk}>返回原判断</Link> : <Link target="_blank" rel="noopener" to={'/research-desk' + (symbol ? '?symbol=' + encodeURIComponent(symbol) : '')}>
        去记录{symbol ? ' ' + symbol + ' ' : ''}判断 ↗
      </Link>} />
    <ResearchLinks symbol={symbol} omit="情景分析" separate />
    <div className="scenario-pair">
      <div className="scenario-modes">
        <Button type={!stress ? 'primary' : 'default'} aria-pressed={!stress} onClick={() => setStress(false)}>反向 DCF</Button>
        <Button type={stress ? 'primary' : 'default'} aria-pressed={stress} onClick={() => setStress(true)}>组合压力测试</Button>
      </div>
      <Button onClick={() => stress ? setRows(positions) : setData(sample)}>重置示例</Button>
    </div>
    <div className="scenario-note">{demo ? '演示数据' : '已修改示例'} · 请替换全部示例值，未读取{symbol ? ' ' + symbol + ' ' : ''}真实行情或持仓。</div>
    {stress ? <Stress rows={rows} update={setRows} /> : <Valuation data={data} update={setData} />}
  </PageShell>;
}
