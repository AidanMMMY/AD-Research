import { analysisCodes } from '@/hooks/useAnalysisCodes';
import { analysisHref } from '@/utils/analysisJourney';
import { useEdition, type Story } from './archive';
import { Link, useSearchParams } from 'react-router-dom';
import PageShell from '@/components/PageShell';
import Sparkline from '@/components/Sparkline';
import './styles.css';


const percent = (value:number) => (100*value).toFixed(2) + '%';
const published = (at:string) => new Date(at).toLocaleString('zh-CN',{
  timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',
});

function Column({story,dates,picked,toggle}:{
  story:Story;dates:string[];picked:string[];toggle:(code:string)=>void;
}) {
  const steady = story.id === 'steady';
  return <article className="edition-story">
    <header>
      <div className="edition-byline">
        <strong>{steady ? '01　趋势与波动' : '02　回撤与修复'}</strong>
        <span>符合 {story.qualified} · 列出 {story.items.length}</span>
      </div>
      <h2>{story.title}</h2>
      <p>{story.rule}</p>
    </header>
    <p className="edition-question">{story.question}</p>
    {!story.items.length ? <p className="edition-empty">本期没有符合条件的股票，保留原筛选标准。</p>
      : <>
        <div className="edition-grid edition-columns">
          <span>展开核对</span><span>21 期</span><span>63 期</span>
          <span>{steady ? '年化波动' : '最大回撤'}</span>
        </div>
        {story.items.map(row => <div className="edition-row" key={row.code}>
          <label>
            <input type="checkbox" aria-label={'对比 '+row.code} checked={picked.includes(row.code)}
              disabled={picked.length >= 10 && !picked.includes(row.code)} onChange={()=>toggle(row.code)} />
          </label>
          <details className="edition-pick">
          <summary className="edition-grid">
            <span><strong>{row.name}</strong><small>{row.code}</small></span>
            <span>{percent(row.month)}</span><span>{percent(row.quarter)}</span>
            <span>{percent(steady ? row.volatility : row.drawdown)}</span>
          </summary>
          <div className="edition-evidence">
            <b>{steady ? '去掉最大单日涨幅后，63 期收益为 ' + percent(row.without_best)
              : '期末较区间最高收盘价 ' + percent(row.below_peak)}</b>
            <p>波动百分位 {percent(row.percentile)} · 年化波动 {percent(row.volatility)} · 最大回撤 {percent(row.drawdown)}</p>
            <Sparkline width="100%" height={52} data={row.window} />
            <div className="edition-byline"><span>{dates[0]}</span><span>{dates[dates.length-1]}</span></div>
            <details>
              <summary>核对本期 {dates.length} 个交易日的复权收盘价</summary>
              <dl>{dates.map((day,i) => <div key={day}><dt>{day}</dt><dd>{row.window[i]}</dd></div>)}</dl>
            </details>
            <Link to={'/instruments/'+encodeURIComponent(row.code)} target="_blank" rel="noreferrer">
              查看当前行情与披露 ↗
            </Link>
          </div>
        </details></div>)}
      </>}
  </article>;
}

export default function DiscoveryEditions() {
  const [params,setParams] = useSearchParams();
  const market = params.get('market') === 'US' ? 'US' : 'A股';
  const week = params.get('week') || undefined;
  const query = useEdition(market,week);
  const issue = query.data?.edition;
  const available = new Set(issue?.stories.flatMap(story=>story.items.map(item=>item.code)));
  const picked = analysisCodes(params.get('picked')).filter(code=>available.has(code)).slice(0,10);
  const via = 'edition.' + (market === 'US' ? 'US' : 'CN') + '.' + issue?.week;
  const updateSelection = (codes:string[]) => {
    const next = new URLSearchParams(params);
    if (codes.length) next.set('picked',codes.join(','));
    else next.delete('picked');
    setParams(next,{replace:true});
  };
  const toggle = (code:string) => updateSelection(picked.includes(code) ? picked.filter(c=>c!==code) : [...picked,code]);
  const setIssue = (next:string,date?:string) => setParams(date ? {market:next,week:date} : {market:next});
  return <PageShell className="edition">
    <header className="edition-head">
      <div><h1>选股专题</h1><p>每周两种观察视角 · 同一市场、同一窗口，分别复核。</p></div>
      <div className="edition-controls">
        {['A股','US'].map(key => <button type="button" key={key} aria-pressed={market===key}
          onClick={() => setIssue(key,week)}>{key === 'US' ? '美股' : 'A 股'}</button>)}
        <select aria-label="查看往期周刊" disabled={!query.data?.weeks.length}
          value={issue?.week ?? ''} onChange={e=>setIssue(market,e.target.value)}>
          {!issue && <option value="">选择期次</option>}
          {query.data?.weeks.map(day => <option key={day} value={day}>{day} 当周</option>)}
        </select>
      </div>
    </header>
    {query.isError ? <div className="edition-empty" role="alert">周刊读取失败。
      <button type="button" onClick={()=>void query.refetch()}>重新读取</button></div>
    : query.isPending ? <p role="status" className="edition-empty">正在读取往期快照…</p>
    : !issue ? <p role="status" className="edition-empty">
      {week ? '该市场未收录所选期次。' : '该市场尚未刊发周刊。'}
      {!!query.data?.weeks.length && <button type="button" onClick={()=>setIssue(market)}>查看最新一期</button>}
    </p> : <div key={market+issue.week}>
      {!week && issue.week !== query.data?.expected && <p role="status">上一周尚未刊发，以下为最近存档。</p>}
      <div className="edition-scope">
        <strong>{issue.dates.length ? '样本截至 '+issue.dates[issue.dates.length-1] : '本周无交易日'}</strong>
        <span>活跃股票 {issue.universe.toLocaleString()} · 可比较 {issue.eligible.toLocaleString()}</span>
        <span>刊发于 {published(issue.published_at)} 北京时间</span>
        <Link to={'/discovery-editions?'+new URLSearchParams({market,week:issue.week})}>本期固定链接</Link>
      </div>
      <details className="edition-method" open={!!issue.reason}>
        <summary>样本、排除原因与数据口径 · {issue.version}</summary>
        <p>{issue.method}</p>
        {!!Object.keys(issue.excluded).length && <p>{Object.entries(issue.excluded).map(([why,n]) => why+' '+n).join(' · ')}</p>}
        <p>{issue.source}</p>
      </details>
      {issue.reason ? <p role="status" className="edition-empty">{issue.reason}</p>
        : <>
          {!!available.size && <nav className="edition-compare" aria-label="专题比较">
            <strong>勾选对比 · {picked.length}/10</strong>
            {picked.length ? <>
              <Link to={analysisHref('/comparison',picked,via)}>收益对比</Link>
              {picked.length > 1 && <Link to={analysisHref('/correlation',picked,via)}>相关性</Link>}
              <button type="button" onClick={()=>updateSelection([])}>清空</button>
            </> : <span>可跨两栏选择。本期用冻结复权价，比较页按当前数据另算。</span>}
          </nav>}
          <div className="edition-stories">
          {issue.stories.map(story => <Column key={story.id} story={story} dates={issue.dates} picked={picked} toggle={toggle} />)}
        </div></>}
    </div>}
  </PageShell>;
}
