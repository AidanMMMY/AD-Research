import { useMarketQuery } from '@/hooks/useMarketQuery';
import MarketSummary from '@/components/MarketSummary';
/**
 * GlobalIndexDetail — 全球速览指数详情页（/global/:code）。
 *
 * 数据契约：GET /macro/indicators/{code}/detail（见 types/macro.ts 的
 * MacroIndicatorDetail）。has_ohlc=true → 蜡烛图（KLineChart）；
 * has_ohlc=false → 折线/面积图（MacroLineChart）。
 *
 * 设计语言：去卡片化（hairline + 排版优先），复用 PageShell / PageHeader /
 * Panel 与共享 .kpi-strip/.kpi-cell（列数走 --kpi-cols，本页 5 列）。
 */

import { profiles } from './profiles';
import { ChartWindow, type Dates } from '@/components/ChartWindow';
import { useMemo, useState } from 'react';
import { useNavigate, useParams, useLocation } from 'react-router-dom';
import './styles.css';
import { Button, Radio, Tag, Typography } from 'antd';
import {
  ArrowLeftOutlined,
  ArrowUpOutlined,
  ArrowDownOutlined,
  MinusOutlined,
} from '@ant-design/icons';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import Panel from '@/components/Panel';
import EmptyState from '@/components/EmptyState';
import LoadingBlock from '@/components/LoadingBlock';
import ReturnTagPct from '@/components/ReturnTagPct';
import KLineChart from '@/components/KLineChart';
import MacroLineChart from '@/components/MacroLineChart';
import { useMacroIndicatorDetail } from '@/api/macro';
import type { MacroCategory } from '@/types/macro';
import {
  formatBp,
  formatMacroValue,
  ohlcBarsToOHLCV,
  type MacroRangeKey,
} from '@/utils/macroDetail';

const { Text } = Typography;

/** 类目 key → 中文名（与速览页 CATEGORY_LABELS 口径一致）。 */
const CATEGORY_LABELS: Record<MacroCategory, string> = {
  rate: '美债利率',
  fx: '外汇',
  commodity: '大宗商品',
  index: '主要指数',
  vol: '情绪·波动',
};

/** 蜡烛图序列的时间范围（默认 6月）。 */
const OHLC_RANGE_OPTIONS: Array<{ label: string; value: MacroRangeKey }> = [
  { label: '1月', value: '1M' },
  { label: '3月', value: '3M' },
  { label: '6月', value: '6M' },
  { label: '1年', value: '1Y' },
  { label: '3年', value: '3Y' },
  { label: '5年', value: '5Y' },
  { label: '全部', value: 'ALL' },
];

/**
 * 基点涨跌标签（rate 类目专用）。
 * 与速览页 BpTag 同一实现：复用全局 return-tag 类（红涨绿跌随
 * data-color-convention 自动切换），数字走 formatBp 纯函数。
 */
function BpTag({ value }: { value: number }) {
  const bp = value * 100; // 百分点 → bp
  const cls = bp > 0 ? 'return-tag--rise' : bp < 0 ? 'return-tag--fall' : 'return-tag--flat';
  return (
    <span className={`return-tag tabular-nums ${cls}`}>
      {bp > 0 ? (
        <ArrowUpOutlined className="return-tag__arrow" aria-label="up" />
      ) : bp < 0 ? (
        <ArrowDownOutlined className="return-tag__arrow" aria-label="down" />
      ) : (
        <MinusOutlined className="return-tag__arrow" aria-label="flat" />
      )}
      {formatBp(value)}
    </span>
  );
}

/** KPI 单元格：小字 label + 等宽数字 value（hairline 分隔由 .kpi-cell 提供）。 */
function KpiCell({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="kpi-cell">
      <div className="gid-kpi__label">{label}</div>
      <div className="gid-kpi__value">{children}</div>
    </div>
  );
}

export default function GlobalIndexDetail() {
  const { code } = useParams();
  return <IndexView key={code} />;
}

function IndexView() {
  const { code } = useParams<{ code: string }>();
  const navigate = useNavigate();

  const { state } = useLocation();
  const back = () => state?.fromList === '/global' || state?.fromList === '/macro' ? navigate(-1) : navigate('/global');
  const [dates, setDates] = useState<Dates>();
  const [rows, setRows] = useState(60);
  const {choice, update, params} = useMarketQuery();
  const rangeOptions = OHLC_RANGE_OPTIONS;
  const effectiveRange = dates ? 'ALL' : choice('range', rangeOptions.map(v => v.value), '6M');
  const {data: detail, isLoading, error, refetch} = useMacroIndicatorDetail(code, effectiveRange, params.get('source') || undefined);
  const fullCandles = detail?.ohlc?.every(b => b.open != null && b.high != null && b.low != null && b.close != null && b.high >= Math.max(b.open,b.close) && b.low <= Math.min(b.open,b.close));
  const klineData = useMemo(
    () => (detail?.ohlc ? ohlcBarsToOHLCV(detail.ohlc) : []),
    [detail],
  );

  const isEmpty =
    !!detail &&
    (detail.has_ohlc ? klineData.length === 0 : (detail.points ?? []).length === 0);

  // ── 加载中 ──
  if (isLoading) {
    return (
      <PageShell maxWidth="wide">
        <Button
          type="text"
          icon={<ArrowLeftOutlined />}
          onClick={back}
          className="ad-mb-3"
        >
          {state?.fromList === '/macro' ? '返回宏观看板' : '返回全球速览'}
        </Button>
        <LoadingBlock size="lg" label="加载中…" />
      </PageShell>
    );
  }

  // ── 404 / 加载失败 / 无数据 ──
  if (error || !detail?.stats || isEmpty) {
    const status = (error as any)?.response?.status;
    return (
      <PageShell maxWidth="wide">
        <Button
          type="text"
          icon={<ArrowLeftOutlined />}
          onClick={back}
          className="ad-mb-3"
        >
          {state?.fromList === '/macro' ? '返回宏观看板' : '返回全球速览'}
        </Button>
        <Panel>
          <EmptyState
            title={status === 404 || isEmpty ? '该指标暂无数据' : '加载指数详情失败'}
            description={
              status === 404 || isEmpty
                ? `代码 ${code} 尚未采集到任何数据，可能未接入或数据源暂时不可用。`
                : '请稍后重试，或返回全球速览查看其它指标。'
            }
            action={
              <Button type="primary" onClick={() => isEmpty ? update({range:'ALL'}) : void refetch()}>
                {isEmpty ? '查看全部区间' : '重试'}
              </Button>
            }
          />
        </Panel>
      </PageShell>
    );
  }

  const { latest, stats, unit, source, category } = detail;
  const info = detail.code === 'global_dxy' && source !== 'yfinance' ? undefined : profiles[detail.code];
  const limited = !stats.last_period || !stats.first_period || Date.parse(stats.last_period) - Date.parse(stats.first_period) < 364 * 86400000;
  const candles = dates ? klineData.filter(b => b.trade_date >= dates.from && b.trade_date <= dates.to) : klineData;
  const line = detail.has_ohlc ? candles.map(b => ({period: b.trade_date, value: b.close})) : detail.points ?? [];
  const start = line[0];
  const end = line[line.length - 1];
  const categoryLabel = CATEGORY_LABELS[category] ?? category;

  return (
    <PageShell maxWidth="wide" className="global-index-detail">
      <Button
        type="text"
        icon={<ArrowLeftOutlined />}
        onClick={back}
        className="ad-mb-3"
      >
        {state?.fromList === '/macro' ? '返回宏观看板' : '返回全球速览'}
      </Button>

      <PageHeader
        eyebrow="全球市场速览"
        title={detail.name_zh || detail.code}
        description={
          <span className="gid-meta">
            <Tag className="gid-meta__code">{info?.name ?? detail.name_en ?? detail.code}</Tag>
            <Text type="secondary">
              {categoryLabel}
              {unit ? ` · 单位：${unit}` : ''}
              {source ? ` · 来源：${source}` : ''}
            </Text>
          </span>
        }
        extra={
          stats.last_period ? (
            <Text type="secondary" className="gid-asof">
              数据日期 {stats.last_period}
            </Text>
          ) : undefined
        }
      />

      {info && <details className="index-guide" key={detail.code}>
        <summary>
          <strong>指数简介</strong>
          <span>{info.summary}</span>
          <span className="guide-action">编制与解读</span>
        </summary>
        <div className="guide-body">
          <div><h2>如何编制</h2><p>{info.method}</p></div>
          <div><h2>读数提示</h2><p>{info.reading}</p></div>
          <a href={info.url} target="_blank" rel="noopener noreferrer">{info.publisher} · 官方资料 ↗</a>
        </div>
      </details>}

      {/* KPI strip：5 列（移动端共享类自动回落 2 列） */}
      <div className="kpi-strip gid-kpi-strip">
        <KpiCell label="最新值">
          {latest ? formatMacroValue(latest.value, unit) : '—'}
        </KpiCell>
        <KpiCell label="较上期">
          {category === 'rate' ? (
            latest?.change_abs != null ? (
              <BpTag value={latest.change_abs} />
            ) : (
              '—'
            )
          ) : (
            <ReturnTagPct value={latest?.change_pct} />
          )}
        </KpiCell>
        <KpiCell label={detail.has_ohlc ? (limited ? '样本最高' : '52 周最高') : '样本内近一年高'}>{formatMacroValue(stats.high_52w, unit)}</KpiCell>
        <KpiCell label={detail.has_ohlc ? (limited ? '样本最低' : '52 周最低') : '样本内近一年低'}>{formatMacroValue(stats.low_52w, unit)}</KpiCell>
        <KpiCell label={detail.has_ohlc ? '库内起始' : '样本起始'}>{stats.first_period ?? '—'}</KpiCell>
      </div>

      <div className="gid-views">
        {/* 主图 Panel：右上时间范围 + 蜡烛/折线 */}
        <Panel
          title="历史走势"
          padding="md"
          extra={
            <div className="gid-range-scroll">
              <Radio.Group
                aria-label="快捷区间" value={dates ? null : effectiveRange}
                onChange={(e) => {
                  setRows(60);
                  setDates(undefined);
                  update({range: e.target.value === '6M' ? null : e.target.value});
                }}
                optionType="button"
                buttonStyle="solid"
                size="small"
              >
                {rangeOptions.map((opt) => (
                  <Radio.Button key={opt.value} value={opt.value}>
                    {opt.label}
                  </Radio.Button>
                ))}
              </Radio.Group>
            </div>
          }
        >
          {detail.has_ohlc && <ChartWindow key={detail.code + effectiveRange} value={dates}
            onChange={value => { setRows(60); setDates(value); }}/>}
          {detail.has_ohlc && stats.count > 10000 && effectiveRange === 'ALL' &&
            <p role="status">单次最多载入最近 10,000 期，更早数据未包含在本区间。</p>}
          {!line.length ? <p role="status">该区间没有交易记录。库内覆盖 {stats.first_period} 至 {stats.last_period}，请修改日期。</p> : <>
          <MarketSummary items={[
            {label:'实际观测', value: line.length + ' 期', hint: start?.period + ' 至 ' + end?.period},
            {label:'期初值', value:formatMacroValue(start?.value, unit)},
            {label:'区间变化', value: !end || line.length < 2 ? '—' : category === 'rate' ? <BpTag value={end.value - start.value}/> :
              start.value > 0 ? <ReturnTagPct value={(end.value / start.value - 1) * 100}/> : '—'},
            {label:'区间低 / 高', value:formatMacroValue(Math.min(...line.map(p => p.value)),unit) + ' / ' + formatMacroValue(Math.max(...line.map(p => p.value)),unit)},
          ]} note={detail.has_ohlc ? (fullCandles ? '区间统计按各期收盘值计算。' : '开高低字段缺失或异常，仅绘制收盘折线。') : '按实际观测计算，样本内近一年高低受所选区间限制。'} />
          {detail.has_ohlc && fullCandles ? (
            <KLineChart
              data={candles}
              overlays={{ ma5: true, ma20: true }}
              adjusted={false}
            />
          ) : (
            <MacroLineChart points={line} unit={unit} />
          )}
          </>}
        </Panel>
        <section className="gid-history" aria-labelledby="gid-history-title">
          <h2 id="gid-history-title">区间观测 · {line.length} 期</h2>
          {/* eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- scrollable table needs keyboard access in Safari */}
          <div className="gid-scroll" key={[detail.code, effectiveRange, dates?.from, dates?.to].join('/')} tabIndex={0}
            role="region" aria-labelledby="gid-history-title">
          <table>
            <thead><tr>
              <th scope="col">数据日期</th>
              <th scope="col">{detail.has_ohlc ? '收盘' : '观测值'}</th>
              <th scope="col">较上期</th>
            </tr></thead>
            <tbody>
              {line.slice(-rows).reverse().map(({period, value}, index) => {
                const prior = line[line.length - index - 2]?.value;
                return (
                  <tr key={period}>
                    <th scope="row">{period}</th>
                    <td>{formatMacroValue(value, unit)}</td>
                    <td>{prior == null ? '—' : category === 'rate'
                      ? <BpTag value={value - prior}/>
                      : prior > 0 ? <ReturnTagPct value={(value / prior - 1) * 100}/> : '—'}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {line.length > rows && <Button block type="text" onClick={() => setRows(r => r + 100)}>
            查看更早 {Math.min(100, line.length - rows)} 期
          </Button>}
          </div>
        </section>
      </div>
    </PageShell>
  );
}
