import { BRAND_SLOGAN } from '../../brand';
import Newsroom from './Newsroom';
import Magazine from './Magazine';
import './command-center.css';

import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  CalendarOutlined, ExperimentOutlined, LineChartOutlined, ReadOutlined, RightOutlined,
  SearchOutlined, StarOutlined, TrophyOutlined,
} from '@ant-design/icons';
import { useQueries, useQuery } from '@tanstack/react-query';
import { useScores } from '@/hooks/useScores';
import { useFavorites } from '@/hooks/useFavorites';
import { usePoolList } from '@/hooks/usePoolDetail';
import { useMarketStream } from '@/hooks/useMarketStream';
import { deskKey, fetchBrief } from '@/api/researchDesk';
import { statsApi } from '@/api/stats';
import { newsApi } from '@/api/news';
import { useFundFlowMarket, useFundFlowSignals, useFundFlowEtf, sortField } from '@/api/fundFlow';
import { formatAmount, formatNumber, formatPercent, formatPercentRaw } from '@/utils/format';
import { formatDateTime } from '@/utils/datetime';
import DigestSummaryCard from '@/components/DigestSummaryCard';
import MarketPanel, { tone } from './MarketPanel';

function ResearchBrief() {
  const query = useQuery({
    queryKey: [...deskKey, 'brief'], queryFn: fetchBrief, staleTime: 30_000,
    refetchInterval: 120_000, retry: false,
  });
  const data = query.data;
  return <nav aria-label="私人研究工具" className="desk-tools">
    <Link to="/research-desk"><ExperimentOutlined /> 研究跟踪
      {data && data.count > 0 && <b>{data.count} 项待核对</b>}
      {data && data.invites > 0 && <b>{data.invites} 个邀请</b>}
    </Link>
    {query.isError && <button type="button" onClick={() => void query.refetch()}>提醒读取失败，重试</button>}
    {data?.items.map(row => <Link key={row.id} to={'/research-desk?case=' + row.id}>
      {row.symbol} · {row.changed ? '报告更新' : '到期'}
    </Link>)}
    <div><Link to="/filing-changes">报告对比</Link>
      <Link to="/holdings-overlap">持仓穿透</Link>
      <Link to="/scenarios">情景分析</Link></div>
  </nav>;
}

function DashboardHeader() {
  const navigate = useNavigate();
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 60_000);
    return () => window.clearInterval(timer);
  }, []);
  const date = now.toLocaleDateString('zh-CN', {
    timeZone: 'Asia/Shanghai', month: 'long', day: 'numeric', weekday: 'long',
  }).replace('星期', '  星期');
  return (
    <header className="desk-header" data-onboard="welcome-dashboard">
      <div className="desk-greeting">
        <h1>{BRAND_SLOGAN.join('')}</h1>
        <p><Link to="/agent-forum" aria-label="几位 AI，进入 AI 圆桌">几位 AI</Link> 又带来了<Link to="/intelligence?view=compare" aria-label="证据，查找报道并核对原文">证据</Link>。我们差点就有结论了。</p>
      </div>
      <span><CalendarOutlined />{date}</span>
      <form role="search" onSubmit={e => {
        e.preventDefault();
        const q = String(new FormData(e.currentTarget).get('q') ?? '').trim();
        if (q) navigate(`/instruments?q=${encodeURIComponent(q)}`);
      }}>
        <SearchOutlined />
        <input name="q" type="search" placeholder="搜索标的名称或代码" aria-label="搜索标的" />
        <button type="submit" aria-label="提交搜索">↵</button>
      </form>
    </header>
  );
}

function PanelMessage({ query, children }: {
  query: { isLoading: boolean; isError: boolean; refetch: () => unknown };
  children: React.ReactNode;
}) {
  return <div className="desk-message" role="status">
    {query.isLoading ? '正在加载…' : query.isError
      ? <>加载失败<button onClick={() => void query.refetch()}>重试</button></>
      : children}
  </div>;
}

const benchmarks = [
  { etf_code: '510300.SH', etf_name: '沪深300ETF' },
  { etf_code: '159915.SZ', etf_name: '创业板ETF' },
  { etf_code: 'SPY.US', etf_name: 'SPY' },
  { etf_code: 'BTC.US', etf_name: 'BTC' },
];

function Watchlist() {
  const fav = useFavorites(6);
  const [showBenchmarks, setShowBenchmarks] = useState(false);
  const rows = showBenchmarks ? benchmarks : fav.favorites.slice(0, 6);
  const feed = useMarketStream(rows.map(row => row.etf_code));
  const ticks = new Map(Object.entries(feed.latest));
  for (const [code, tick] of ticks) {
    const base = code.replace(/\.(SH|SZ|SS|BJ)$/i, '');
    if (!ticks.has(base)) ticks.set(base, tick);
  }
  return (
    <section className="desk-panel desk-watch" aria-label="关注行情">
      <div className="desk-head">
        <h2><StarOutlined />我的自选</h2>
        <div className="desk-watch-tabs">
          <div className="desk-tabs" role="group" aria-label="关注列表">
            <button aria-pressed={!showBenchmarks} onClick={() => setShowBenchmarks(false)}>最近添加</button>
            <button aria-pressed={showBenchmarks} onClick={() => setShowBenchmarks(true)}>常用标的</button>
          </div>
          {rows.length > 0 && (feed.error
            ? <button className="desk-retry" onClick={feed.reconnect}>行情重连</button>
            : <span className={feed.isConnected ? 'desk-online' : ''}>{feed.isConnected ? '行情已连接' : '连接中'}</span>)}
        </div>
        <Link to="/favorites" aria-label="管理自选">管理<RightOutlined /></Link>
      </div>
      {rows.length === 0 ? <PanelMessage query={fav}>
        暂无自选标的 <Link to="/instruments">去添加</Link>
      </PanelMessage> : <div className="desk-tape">
        {rows.map(({ etf_code: code, etf_name: name }) => {
          const tick = ticks.get(code) ?? ticks.get(code.replace(/\.(SH|SZ|SS|BJ)$/i, ''));
          // A missing close is encoded as zero by the price stream.
          const price = tick?.price || undefined;
          const change = price == null ? undefined : tick?.change_pct;
          return (
            <Link key={code} to={`/instruments/${code}`} className="desk-watch-row desk-row">
              <span><b>{name || tick?.name || code}</b><small>{code}</small></span>
              <span><span className="ad-sr-only">收盘价</span>{price != null ? formatNumber(price, price >= 100 ? 2 : 3) : '—'}
                <small title={tick?.ts ? formatDateTime(tick.ts, 'YYYY-MM-DD') : undefined}>
                  {tick?.ts ? formatDateTime(tick.ts, 'MM/DD') : tick ? '日期未知' : '暂无报价'}
                </small>
              </span>
              <span className={`desk-change ${tone(change)}`}><span className="ad-sr-only">涨跌幅</span>{formatPercentRaw(change)}</span>
            </Link>
          );
        })}
      </div>}
    </section>
  );
}

function Briefing() {
  const query = useQuery({
    queryKey: ['dashboard-briefing', '24h', 100],
    queryFn: async () => (await newsApi.briefing(100)).data.items,
    staleTime: 60_000,
    refetchInterval: 300_000,
  });
  const items = query.data?.slice(0, 100) ?? [];
  const hot = items.some(item => item.kind === 'rated');
  const hints = items.some(item => item.kind === 'hint');
  return (
    <section className="desk-panel desk-news" aria-label="要闻速递">
      <div className="desk-head">
        <h2><ReadOutlined />{hot ? '要闻速递' : hints ? '事件线索' : '最新资讯'}</h2>
        {hints && <small>线索按标题匹配</small>}
        <Link to="/news" aria-label="全部要闻">全部<RightOutlined /></Link>
      </div>
      {!items.length ? <PanelMessage query={query}>近 24 小时暂无资讯</PanelMessage> :
        <div className="desk-scroll" role="region" aria-label={`近 24 小时资讯，${items.length} 条`}>
          {items.map(article => (
            <Link className="desk-article" state={{fromList:"/"}} key={article.id} to={`/news/${article.id}`}>
              <b title={article.title}>{article.title}</b>
              <small><time title={formatDateTime(article.published_at)}>{formatDateTime(article.published_at, 'MM/DD HH:mm')}</time>
                {article.kind === 'rated' ? '要闻' : article.kind === 'hint' ? article.topic + '线索' : '最新'} · {article.source}</small>
              {article.symbols.length > 0 && <span>{article.symbols.join('  ')}</span>}
            </Link>
          ))}
        </div>}
    </section>
  );
}

function Rankings() {
  const query = useScores({ limit: 25 });
  const dates = [...new Set(query.data?.items.map(item =>
    [item.market, item.trade_date].filter(Boolean).join(' ')).filter(Boolean))];
  const template = query.data?.template_id;
  const suffix = template == null ? '' : '?template_id=' + template;
  return (
    <section className="desk-panel desk-scores" aria-label="综合评分">
      <div className="desk-head">
        <h2><TrophyOutlined />综合评分</h2>
        {template != null && <small>模板 #{template}</small>}
        <Link to="/scores">排名<RightOutlined /></Link>
      </div>
      {!query.data?.items?.length ? <PanelMessage query={query}>暂无评分</PanelMessage> : <>
        <small className="desk-score-dates">评分交易日 {dates.join(' · ') || query.data.trade_date || '未知'}</small>
        <div className="desk-scroll" role="region" aria-label="综合评分排名列表">
          <div className="desk-rank desk-caption"><span>当前范围排名 · 标的</span><span>近一月</span><span>评分</span></div>
          {query.data.items.slice(0, 25).map((item, i) => (
            <Link className="desk-rank desk-row" key={item.etf_code} to={`/instruments/${item.etf_code}${suffix}`}>
              <span><i>{item.rank_overall ?? i + 1}</i><b title={[item.etf_code, item.market, item.trade_date].filter(Boolean).join(" · ")}>{item.name_zh || item.etf_name || item.etf_code}</b></span>
              <span className={tone(item.return_1m)}>{formatPercent(item.return_1m)}</span>
              <strong>{formatNumber(item.composite_score, 1)}</strong>
            </Link>
          ))}
        </div>
      </>}
    </section>
  );
}

function Flow() {
  const market = useFundFlowMarket();
  const signals = useFundFlowSignals({ sort: sortField('composite_score'), page_size: 20 });
  const etf = useFundFlowEtf({ sort: sortField('premium_rate'), page_size: 1 });
  const premium = etf.data?.[0];
  const total = market.data?.total_main_net_inflow;
  return (
    <section className="desk-panel desk-flow" aria-label="资金流向">
      <div className="desk-head">
        <h2><LineChartOutlined />资金流向</h2>
        <Link to="/fund-flow">监控<RightOutlined /></Link>
      </div>
      {total == null ? <PanelMessage query={market}>
        {market.data?.trade_date && (market.data.sh_main_net_inflow != null || market.data.sz_main_net_inflow != null)
          ? <Link to={'/fund-flow?date='+market.data.trade_date}>{market.data.trade_date} · 全市场汇总缺失，查看沪深分项 →</Link>
          : '暂无沪深资金数据'}
      </PanelMessage> :
        <div className="desk-inflow">
          <small>沪深主力净流入 · {market.data?.trade_date}</small>
          <strong className={tone(total)}>{total < 0 ? '−' : total > 0 ? '+' : ''}{formatAmount(Math.abs(total))}元</strong>
          {market.data?.total_main_net_pct != null && <small>占比 {formatPercentRaw(market.data.total_main_net_pct)}</small>}
        </div>}
      <div className="desk-scroll" role="region" aria-label="资金信号列表">
        <div className="desk-flow-line desk-caption">
          <span>资金信号</span><span>标的名称</span><span>交易日</span><span>综合分</span>
        </div>
        {signals.data?.length ? signals.data.map(row => (
          <Link className="desk-flow-line desk-row" key={row.ts_code} to={`/instruments/${row.ts_code}`}>
            <span className="desk-flow-code">{row.ts_code}</span>
            <b title={row.name || '暂无匹配名称'}>{row.name || '—'}</b>
            <time dateTime={row.trade_date}>{row.trade_date}</time>
            <strong>{formatNumber(row.composite_score, 1)}</strong>
          </Link>
        )) : <PanelMessage query={signals}>暂无资金信号</PanelMessage>}
      </div>
      {premium?.premium_rate != null ? <Link className="desk-premium" to={`/fund-flow?tab=etf&order=-premium_rate&date=${premium.trade_date}`}>
        ETF 折溢价最高 · {premium.ts_code}
        <b className={tone(premium.premium_rate)}>{formatPercentRaw(premium.premium_rate)}</b>
      </Link> : <PanelMessage query={etf}>暂无 ETF 溢价数据</PanelMessage>}
    </section>
  );
}

const metrics = ['etf-count', 'score-count', 'category-count'] as const;

function Coverage() {
  const pools = usePoolList();
  const [instruments, scores, categories] = useQueries({
    queries: metrics.map(key => ({
      queryKey: ['stats-overview', key],
      queryFn: () => statsApi.metric(key),
      staleTime: 60_000,
      refetchOnWindowFocus: false,
      retry: false,
    })),
  });
  const queries = [instruments, scores, categories, pools];
  const failed = queries.filter(q => q.isError);
  const updated = Math.min(...queries.map(q => q.dataUpdatedAt));
  return (
    <div className="desk-coverage">
      <Link to="/instruments">标的总数 <b>{formatNumber(instruments.data, 0)}</b></Link>
      <Link to="/scores">评分记录 <b>{formatNumber(scores.data, 0)}</b></Link>
      <Link to="/instruments">标的分类 <b>{formatNumber(categories.data, 0)}</b></Link>
      <Link to="/pools">标的池 <b>{formatNumber(pools.data?.length, 0)}</b></Link>
      {failed.length > 0
        ? <button type="button" onClick={() => failed.forEach(q => void q.refetch())}>统计加载失败，重试</button>
        : <small>{updated ? '统计读取于 ' + formatDateTime(new Date(updated).toISOString()) : '正在读取统计…'}</small>}
    </div>
  );
}

export default function Dashboard() {
  return (
    <div className="research-desk" id="desk-top">
      <DashboardHeader />
      <ResearchBrief />
      <Newsroom />
      <div className="desk-cover">
        <MarketPanel />
        <DigestSummaryCard />
      </div>
      <Magazine />
      <section id="desk-data" aria-label="数据工作台">
        <div className="mag-mast"><h2>数据工作台</h2><a href="#desk-top">回到页首 ↑</a></div>
        <div className="desk-grid">
          <Watchlist />
          <Briefing />
          <Rankings />
          <Flow />
        </div>
        <Coverage />
      </section>
    </div>
  );
}
